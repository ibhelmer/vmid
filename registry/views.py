import logging
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Count, Q
from django.http import JsonResponse, Http404
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from .auth import require_actor
from .forms import ClassroomForm, GroupForm, RenameForm, ReserveForm, RetireForm, ShareForm, TransferForm, AllocationEditForm
from .models import Allocation, Classroom, ProjectGroup, Identity, LegacyVMID
from . import services as svc
from .proxmox import ProxmoxAPI, AllocatorError

log=logging.getLogger(__name__)

def api_error(request, exc):
    log.warning("Proxmox check failed: %s (%s)", type(exc).__name__, getattr(exc,"status","connection/config"))
    messages.error(request,"Proxmox kunne ikke kontrollere VMID'et. Ingen ny tildeling blev gemt. Kontakt drift, hvis fejlen fortsætter.")

@require_GET
def health(request):
    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
            c.fetchone()
    except Exception:
        return JsonResponse({"status":"unavailable"},status=503)
    return JsonResponse({"status":"ok"})

def classroom(request,pk):
    return get_object_or_404(svc.classrooms_for(request.actor).select_related("owner"),pk=pk)
def group(request,pk):
    return get_object_or_404(svc.groups_for(request.actor).select_related("classroom","classroom__owner"),pk=pk)
def allocation(request,vmid):
    return get_object_or_404(svc.allocations_for(request.actor).select_related("group__classroom","assigned_by"),pk=vmid)

@require_GET
@require_actor
def dashboard(request):
    rooms=svc.classrooms_for(request.actor).select_related("owner").annotate(
        group_count=Count("groups",distinct=True),
        vm_count=Count("groups__allocations",distinct=True),
    ).order_by("-year","education","class_no")
    items=svc.allocations_for(request.actor)
    stats={
        "classes": rooms.filter(archived=False).count(),
        "groups": svc.groups_for(request.actor).filter(archived=False,classroom__archived=False).count(),
        "reserved": items.filter(status=Allocation.Status.RESERVED).count(),
        "confirmed": items.filter(status=Allocation.Status.CONFIRMED).count(),
    }
    q=request.GET.get("q","").strip()[:120]
    if q:
        rooms=rooms.filter(name__icontains=q)
    page=Paginator(rooms,20).get_page(request.GET.get("page"))
    recent=items.select_related("group__classroom","assigned_by")[:6]
    return render(request,"registry/dashboard.html",{"page":page,"stats":stats,"recent":recent,"q":q})

@require_http_methods(["GET","POST"])
@require_actor
def class_new(request):
    form=ClassroomForm(request.POST if request.method=="POST" else None,actor=request.actor)
    if request.method=="POST" and form.is_valid():
        try:
            room=svc.create_class(request.actor,form.cleaned_data)
        except svc.RegistryError as exc:
            form.add_error(None,str(exc))
        else:
            messages.success(request,"Klassen er oprettet.")
            return redirect("class-detail",pk=room.pk)
    return render(request,"registry/class_new.html",{"form":form})

@require_GET
@require_actor
def class_detail(request,pk):
    room=classroom(request,pk)
    gs=room.groups.annotate(vm_count=Count("allocations"),reserved_count=Count("allocations",filter=Q(allocations__status="reserved")))
    owner_controls=svc.can_share(room,request.actor)
    return render(request,"registry/class_detail.html",{
        "room":room,"groups":gs,"group_form":GroupForm(actor=request.actor),
        "owner_controls":owner_controls,"rename_form":RenameForm(initial={"name":room.name}),"share_form":ShareForm(room=room) if owner_controls else None,
        "transfer_form":TransferForm(room=room) if request.actor.is_admin else None,
    })

@require_POST
@require_actor
def class_rename(request,pk):
    room=classroom(request,pk)
    form=RenameForm(request.POST)
    if form.is_valid():
        try:
            svc.rename_class(request.actor,room.pk,form.cleaned_data["name"])
            messages.success(request,"Holdbetegnelsen er opdateret.")
        except svc.RegistryError as exc:
            messages.error(request,str(exc))
    else:
        messages.error(request,"Angiv en gyldig holdbetegnelse.")
    return redirect("class-detail",pk=pk)

@require_POST
@require_actor
def group_new(request,pk):
    room=classroom(request,pk)
    form=GroupForm(request.POST,actor=request.actor)
    if form.is_valid():
        try:
            g=svc.add_group(request.actor,room.pk,form.cleaned_data)
        except svc.RegistryError as exc:
            messages.error(request,str(exc))
        else:
            messages.success(request,"Gruppen er oprettet.")
            return redirect("group-detail",pk=g.pk)
    else:
        messages.error(request,"Gruppen blev ikke oprettet: "+"; ".join(str(e) for errors in form.errors.values() for e in errors))
    return redirect("class-detail",pk=pk)

@require_POST
@require_actor
def class_status(request,pk,action):
    room=classroom(request,pk)
    if action not in ("archive","restore"):
        raise Http404
    try:
        svc.set_class_archived(request.actor,room.pk,action=="archive")
        messages.success(request,"Klassens status er opdateret.")
    except svc.RegistryError as exc:
        messages.error(request,str(exc))
    return redirect("class-detail",pk=pk)

@require_POST
@require_actor
def share_add(request,pk):
    room=classroom(request,pk)
    form=ShareForm(request.POST,room=room)
    if form.is_valid():
        try:
            svc.share_class(request.actor,room.pk,form.cleaned_data["teacher"])
            messages.success(request,"Medunderviseren har nu adgang.")
        except svc.RegistryError as exc:
            messages.error(request,str(exc))
    else:
        messages.error(request,"Vælg en registreret, aktiv underviser.")
    return redirect("class-detail",pk=pk)

@require_POST
@require_actor
def share_remove(request,pk,teacher_id):
    room=classroom(request,pk)
    teacher=get_object_or_404(room.teachers,pk=teacher_id)
    svc.share_class(request.actor,room.pk,teacher,remove=True)
    messages.success(request,"Medunderviserens klasseadgang er fjernet.")
    return redirect("class-detail",pk=pk)

@require_POST
@require_actor
def transfer(request,pk):
    room=classroom(request,pk)
    form=TransferForm(request.POST,room=room)
    if form.is_valid():
        try:
            svc.transfer_class(request.actor,room.pk,form.cleaned_data["teacher"])
            messages.success(request,"Klasseansvaret er overført.")
        except svc.RegistryError as exc:
            messages.error(request,str(exc))
    else:
        messages.error(request,"Vælg en gyldig bruger.")
    return redirect("class-detail",pk=pk)

@require_GET
@require_actor
def group_detail(request,pk):
    g=group(request,pk)
    rows=Paginator(g.allocations.select_related("assigned_by"),25).get_page(request.GET.get("page"))
    form=ReserveForm(initial={"owner":f"{g.classroom.name}, gruppe {g.code}"})
    return render(request,"registry/group_detail.html",{
        "group":g,"room":g.classroom,"page":rows,"reserve_form":form,
        "rename_form":RenameForm(initial={"name":g.name}),
    })

@require_POST
@require_actor
def group_status(request,pk,action):
    g=group(request,pk)
    if action not in ("archive","restore"):
        raise Http404
    try:
        svc.set_group_archived(request.actor,g.pk,action=="archive")
        messages.success(request,"Gruppens status er opdateret.")
    except svc.RegistryError as exc:
        messages.error(request,str(exc))
    return redirect("group-detail",pk=pk)

@require_POST
@require_actor
def group_rename(request,pk):
    g=group(request,pk)
    form=RenameForm(request.POST)
    if form.is_valid():
        try:
            svc.rename_group(request.actor,g.pk,form.cleaned_data["name"])
            messages.success(request,"Gruppenavnet er opdateret.")
        except svc.RegistryError as exc:
            messages.error(request,str(exc))
    return redirect("group-detail",pk=pk)

@require_POST
@require_actor
def reserve(request,pk):
    g=group(request,pk)
    form=ReserveForm(request.POST)
    if form.is_valid():
        try:
            item=svc.reserve(request.actor,g.pk,form.cleaned_data)
        except svc.RegistryError as exc:
            form.add_error(None,str(exc))
        except AllocatorError as exc:
            api_error(request,exc)
        else:
            messages.success(request,f"VMID {item.vmid} er reserveret i registeret.")
            return redirect("allocation-detail",vmid=item.vmid)
    return render(request,"registry/group_detail.html",{
        "group":g,"room":g.classroom,
        "page":Paginator(g.allocations.select_related("assigned_by"),25).get_page(1),
        "reserve_form":form,"rename_form":RenameForm(initial={"name":g.name}),
    },status=400)

@require_GET
@require_actor
def allocation_list(request):
    items=svc.allocations_for(request.actor).select_related("group__classroom","assigned_by")
    q=request.GET.get("q","").strip()[:120]
    status=request.GET.get("status","")
    if q:
        cond=Q(owner__icontains=q)|Q(vm_name__icontains=q)|Q(group__classroom__name__icontains=q)
        if q.isascii() and q.isdigit() and len(q)==9:
            cond|=Q(vmid=int(q))
        items=items.filter(cond)
    if status in Allocation.Status.values:
        items=items.filter(status=status)
    return render(request,"registry/allocations.html",{
        "page":Paginator(items,30).get_page(request.GET.get("page")),"q":q,
        "status":status,"statuses":Allocation.Status.choices,
    })

@require_GET
@require_actor
def allocation_detail(request,vmid):
    item=allocation(request,vmid)
    return render(request,"registry/allocation_detail.html",{
        "item":item,"events":item.events.select_related("actor"),"retire_form":RetireForm(),
        "edit_form":AllocationEditForm(initial={"owner":item.owner,"purpose":item.purpose}),
    })

@require_POST
@require_actor
def allocation_check(request,vmid):
    item=allocation(request,vmid)
    try:
        api=ProxmoxAPI.from_env()
        if api.is_available(vmid):
            messages.success(request,f"VMID {vmid} er ledigt i Proxmox på kontroltidspunktet.")
        else:
            messages.warning(request,f"VMID {vmid} er optaget i Proxmox. Kontrollér navn og type før bekræftelse.")
    except AllocatorError as exc:
        api_error(request,exc)
    return redirect("allocation-detail",vmid=vmid)

@require_POST
@require_actor
def allocation_confirm(request,vmid):
    item=allocation(request,vmid)
    try:
        svc.confirm(request.actor,item.vmid)
        messages.success(request,"VM/CT er verificeret og tildelingen bekræftet.")
    except svc.RegistryError as exc:
        messages.error(request,str(exc))
    except AllocatorError as exc:
        api_error(request,exc)
    return redirect("allocation-detail",vmid=vmid)

@require_POST
@require_actor
def allocation_retire(request,vmid):
    item=allocation(request,vmid)
    form=RetireForm(request.POST)
    if form.is_valid():
        try:
            svc.retire(request.actor,item.vmid,form.cleaned_data["reason"])
            messages.success(request,"Tildelingen er afsluttet. VMID genbruges ikke, og VM'en er ikke slettet.")
        except svc.RegistryError as exc:
            messages.error(request,str(exc))
    else:
        messages.error(request,"Angiv en begrundelse.")
    return redirect("allocation-detail",vmid=vmid)

@require_POST
@require_actor
def allocation_edit(request,vmid):
    item=allocation(request,vmid)
    form=AllocationEditForm(request.POST)
    if form.is_valid():
        try:
            svc.update_assignment(request.actor,item.vmid,form.cleaned_data)
            messages.success(request,"Tildelingsoplysningerne er opdateret.")
        except svc.RegistryError as exc:
            messages.error(request,str(exc))
    else:
        messages.error(request,"Angiv gyldig modtager og formål.")
    return redirect("allocation-detail",vmid=vmid)

@require_GET
@require_actor
def legacy_list(request):
    if not request.actor.is_admin:
        raise PermissionDenied
    rows=LegacyVMID.objects.order_by("vmid")
    q=request.GET.get("q","").strip()[:100]
    if q:
        cond=Q(owner__icontains=q)
        if q.isascii() and q.isdigit() and len(q)<=9:
            cond|=Q(vmid=int(q))
        rows=rows.filter(cond)
    return render(request,"registry/legacy.html",{"page":Paginator(rows,30).get_page(request.GET.get("page")),"q":q})
