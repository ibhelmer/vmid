"""Transactional services. Every write is scoped to an authorized classroom."""
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from .models import Allocation, Classroom, ProjectGroup, Event, LegacyVMID, Identity
from .numbering import CATEGORIES, TEACHING, make_vmid
from .proxmox import ProxmoxAPI, AllocatorError

class RegistryError(Exception):
    pass

def classrooms_for(actor):
    if actor.role == Identity.Role.ADMIN:
        return Classroom.objects.all()
    if actor.role == Identity.Role.TEACHER:
        return Classroom.objects.filter(Q(owner=actor)|Q(teachers=actor)).distinct()
    return Classroom.objects.none()

def groups_for(actor):
    return ProjectGroup.objects.filter(classroom__in=classrooms_for(actor))
def allocations_for(actor):
    return Allocation.objects.filter(group__classroom__in=classrooms_for(actor))

def can_manage(room, actor):
    return actor.is_admin or (actor.role==Identity.Role.TEACHER and
        (room.owner_id==actor.pk or room.teachers.filter(pk=actor.pk).exists()))

def can_share(room,actor):
    return actor.is_admin or (actor.role==Identity.Role.TEACHER and room.owner_id==actor.pk)

def lock_room(pk,actor):
    room=Classroom.objects.select_for_update().get(pk=pk)
    if not can_manage(room,actor):
        raise PermissionDenied
    return room

def lock_group(pk,actor):
    # Lock order always classroom then group, including allocation/archival.
    group_ref=ProjectGroup.objects.only("classroom_id").get(pk=pk)
    room=lock_room(group_ref.classroom_id,actor)
    group=ProjectGroup.objects.select_for_update().get(pk=pk)
    return room,group

@transaction.atomic
def create_class(actor, data):
    year, education, class_no=data["year"],data["education"],data["class_no"]
    if actor.role not in (Identity.Role.TEACHER, Identity.Role.ADMIN):
        raise PermissionDenied
    if not actor.is_admin and (education not in TEACHING or class_no==0):
        raise PermissionDenied
    if not timezone.localdate().year<=year<=2099 or year<2026 or education not in CATEGORIES or not 0<=class_no<=9:
        raise RegistryError("Ugyldig klasse eller år.")
    try:
        with transaction.atomic():
            room=Classroom.objects.create(owner=actor,year=year,education=education,class_no=class_no,name=data["name"])
    except IntegrityError:
        raise RegistryError("Klassenummeret eller holdbetegnelsen er allerede registreret for året og uddannelsen.") from None
    ProjectGroup.objects.create(classroom=room,group_no=0,name="Fælles VM'er")
    if class_no:
        ProjectGroup.objects.create(classroom=room,group_no=99,name="Undervisergruppe")
    return room

@transaction.atomic
def rename_class(actor, room_id, name):
    room=lock_room(room_id,actor)
    if not can_share(room,actor):
        raise PermissionDenied
    if room.archived:
        raise RegistryError("Genåbn klassen først.")
    try:
        with transaction.atomic():
            room.name=name
            room.save(update_fields=["name"])
    except IntegrityError:
        raise RegistryError("Holdbetegnelsen er allerede registreret for året og uddannelsen.") from None

@transaction.atomic
def add_group(actor, room_id, data):
    room=lock_room(room_id,actor)
    if room.archived or room.class_no==0:
        raise RegistryError("Gruppen kan ikke oprettes i denne klasse.")
    n=data["group_no"]
    if not 1<=n<=98 or (n>89 and not actor.is_admin):
        raise RegistryError("Gruppenummeret er reserveret eller uden for intervallet.")
    try:
        with transaction.atomic():
            return ProjectGroup.objects.create(classroom=room,group_no=n,name=data["name"])
    except IntegrityError:
        raise RegistryError("Gruppenummeret er allerede i brug.") from None

@transaction.atomic
def set_class_archived(actor,room_id,archived):
    room=lock_room(room_id,actor)
    if not can_share(room,actor):
        raise PermissionDenied
    room.archived=archived
    room.save(update_fields=["archived"])

@transaction.atomic
def set_group_archived(actor,group_id,archived):
    room,group=lock_group(group_id,actor)
    if not archived and room.archived:
        raise RegistryError("Genåbn klassen først.")
    group.archived=archived
    group.save(update_fields=["archived"])

@transaction.atomic
def rename_group(actor,group_id,name):
    room,group=lock_group(group_id,actor)
    if room.archived or group.archived:
        raise RegistryError("Genåbn gruppen først.")
    group.name=name
    group.save(update_fields=["name"])

@transaction.atomic
def share_class(actor,room_id,teacher,remove=False):
    room=lock_room(room_id,actor)
    if not can_share(room,actor):
        raise PermissionDenied
    if remove:
        room.teachers.remove(teacher)
    else:
        if teacher.role!=Identity.Role.TEACHER or teacher.pk==room.owner_id:
            raise RegistryError("Vælg en aktiv underviser, der ikke er klasseansvarlig.")
        room.teachers.add(teacher)

@transaction.atomic
def transfer_class(actor,room_id,teacher):
    if not actor.is_admin:
        raise PermissionDenied
    room=lock_room(room_id,actor)
    if teacher.role not in (Identity.Role.ADMIN,Identity.Role.TEACHER):
        raise RegistryError("Vælg en aktiv bruger.")
    room.owner=teacher
    room.teachers.remove(teacher)
    room.save(update_fields=["owner"])

@transaction.atomic
def reserve(actor,group_id,data,api=None):
    room,group=lock_group(group_id,actor)
    prior=Allocation.objects.filter(request_id=data["request_id"]).first()
    if prior:
        if prior.group_id==group.pk and prior.assigned_by_id==actor.pk:
            return prior
        raise RegistryError("Denne tildelingsanmodning er allerede anvendt.")
    if room.archived or group.archived:
        raise RegistryError("Klassen eller gruppen er arkiveret.")
    if room.year!=timezone.localdate().year:
        raise RegistryError("VMID skal bruge aktuelt oprettelsesår; opret en klasse for det nye kalenderår.")
    api=api or ProxmoxAPI.from_env()
    base=make_vmid(room.year,room.education,room.class_no,group.group_no,1)
    used=set(Allocation.objects.filter(vmid__range=(base,base+98)).values_list("vmid",flat=True))
    used.update(LegacyVMID.objects.filter(vmid__range=(base,base+98)).values_list("vmid",flat=True))
    # Global cluster inventory, plus exact check of the candidate. A database reserve
    # is not an atomic Proxmox reservation; creating clients must use this service.
    inventory=api.resources()
    for serial in range(1,100):
        vmid=make_vmid(room.year,room.education,room.class_no,group.group_no,serial)
        if vmid in used or vmid in inventory or not api.is_available(vmid):
            continue
        try:
            with transaction.atomic():
                allocation=Allocation.objects.create(
                    vmid=vmid, group=group, year=room.year, education=room.education,
                    class_no=room.class_no, group_no=group.group_no, serial=serial,
                    request_id=data["request_id"], owner=data["owner"], assigned_by=actor,
                    purpose=data["purpose"],vm_name=data["vm_name"],kind=data["kind"],
                )
                Event.objects.create(allocation=allocation,actor=actor,action="reserved")
        except IntegrityError:
            raise RegistryError("En anden tildeling kolliderede med denne. Prøv igen.") from None
        return allocation
    raise RegistryError("Gruppen har ingen ledige løbenumre (01–99).")

def lock_allocation(actor,vmid):
    ref=Allocation.objects.only("group_id").get(pk=vmid)
    lock_group(ref.group_id,actor)
    return Allocation.objects.select_for_update().get(pk=vmid)

@transaction.atomic
def confirm(actor,vmid,api=None):
    item=lock_allocation(actor,vmid)
    if item.status!=Allocation.Status.RESERVED:
        raise RegistryError("Kun en reservation kan bekræftes.")
    api=api or ProxmoxAPI.from_env()
    observed=api.resources().get(vmid)
    if observed is None or observed.get("name")!=item.vm_name or observed.get("type")!=item.kind:
        raise RegistryError("VM/CT er ikke synlig, eller navn/type matcher ikke reservationen.")
    item.status=Allocation.Status.CONFIRMED
    item.confirmed_at=timezone.now()
    item.save(update_fields=["status","confirmed_at"])
    Event.objects.create(allocation=item,actor=actor,action="confirmed",detail=f"Node: {observed.get('node','ukendt')}"[:500])
    return item

@transaction.atomic
def retire(actor,vmid,reason):
    item=lock_allocation(actor,vmid)
    if item.status==Allocation.Status.RETIRED:
        raise RegistryError("VMID er allerede afsluttet.")
    item.status=Allocation.Status.RETIRED
    item.retired_at=timezone.now()
    item.retire_reason=reason
    item.save(update_fields=["status","retired_at","retire_reason"])
    Event.objects.create(allocation=item,actor=actor,action="retired",detail=reason)
    return item

@transaction.atomic
def update_assignment(actor,vmid,data):
    item=lock_allocation(actor,vmid)
    if item.status==Allocation.Status.RETIRED:
        raise RegistryError("Afsluttede tildelinger kan ikke ændres.")
    old_owner=item.owner
    item.owner=data["owner"]
    item.purpose=data["purpose"]
    item.save(update_fields=["owner","purpose"])
    Event.objects.create(allocation=item,actor=actor,action="updated",detail=f"Tidligere modtager: {old_owner}; modtager/formål opdateret."[:500])
    return item
