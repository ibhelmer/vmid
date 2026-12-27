"""Domain, security, UI, and PostgreSQL concurrency regression tests."""
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, Client
from django.urls import reverse
from django.utils import timezone
from .auth import role_for_claims, verified_identity
from .models import Identity, Classroom, ProjectGroup, Allocation, Event, LegacyVMID
from .numbering import make_vmid
from .proxmox import AllocatorError
from . import services as svc

class FakeAPI:
    def __init__(self, resources=None, hidden=None):
        self.items=dict(resources or {})
        self.hidden=set(hidden or ())
    def resources(self):
        return dict(self.items)
    def is_available(self,vmid):
        return vmid not in self.items and vmid not in self.hidden

def actor(label, role=Identity.Role.TEACHER):
    return Identity.objects.create(issuer=settings.OIDC_ISSUER,subject=label,name=label,email=label+"@test.invalid",role=role)

def class_data(**changes):
    return {"year":timezone.localdate().year,"education":11,"class_no":2,"name":"CYB-CSD-Test"}|changes

def req_data(**changes):
    return {"request_id":uuid.uuid4(),"owner":"Projektgruppe 03","vm_name":"cyb-gr03-dev","kind":"qemu","purpose":"Undervisning"}|changes

def sign_in(client,user):
    session=client.session
    session["identity_id"]=user.pk
    session["auth_time"]=time.time()
    session.save()

class NumberingAndServices(TestCase):
    def setUp(self):
        self.user=actor("Lektor")
        self.other=actor("Kollega")
        self.admin=actor("Administrator",Identity.Role.ADMIN)
        self.room=svc.create_class(self.user,class_data())
        self.group=svc.add_group(self.user,self.room.pk,{"group_no":3,"name":"Gruppe 03"})
        self.base=make_vmid(self.room.year,11,2,3,1)
    def test_numbering(self):
        self.assertEqual(make_vmid(2026,11,2,3,1),261120301)
        self.assertEqual(make_vmid(2026,15,1,3,1),261510301)
        self.assertEqual(make_vmid(2099,99,9,99,99),999999999)
        with self.assertRaises(ValueError): make_vmid(2026,11,0,3,1)
    def test_auto_groups_and_class_unique(self):
        self.assertEqual(list(self.room.groups.values_list("group_no",flat=True)),[0,3,99])
        with self.assertRaises(svc.RegistryError):
            svc.create_class(self.other,class_data(name="Different"))
        with self.assertRaises(svc.RegistryError):
            svc.create_class(self.other,class_data(class_no=3,name="cyb-csd-test"))
    def test_teacher_cannot_system_or_classless(self):
        with self.assertRaises(PermissionDenied):
            svc.create_class(self.user,class_data(education=0,class_no=0))
        root=svc.create_class(self.admin,class_data(education=0,class_no=0,name="SYSTEM"))
        self.assertEqual(list(root.groups.values_list("group_no",flat=True)),[0])
        with self.assertRaises(svc.RegistryError): svc.add_group(self.admin,root.pk,{"group_no":1,"name":"Ugyldig"})
    def test_shared_class_permissions(self):
        self.assertFalse(svc.can_manage(self.room,self.other))
        with self.assertRaises(PermissionDenied): svc.reserve(self.other,self.group.pk,req_data(),FakeAPI())
        svc.share_class(self.user,self.room.pk,self.other)
        self.assertTrue(svc.can_manage(self.room,self.other))
        item=svc.reserve(self.other,self.group.pk,req_data(),FakeAPI())
        self.assertEqual(item.assigned_by,self.other)
        with self.assertRaises(PermissionDenied): svc.set_class_archived(self.other,self.room.pk,True)
        svc.share_class(self.user,self.room.pk,self.other,remove=True)
        self.assertFalse(svc.can_manage(self.room,self.other))
    def test_admin_transfer(self):
        svc.transfer_class(self.admin,self.room.pk,self.other)
        self.room.refresh_from_db()
        self.assertEqual(self.room.owner,self.other)
        self.assertFalse(svc.can_manage(self.room,self.user))
        self.assertTrue(svc.can_manage(self.room,self.admin))
    def test_proxmox_inventory_hidden_and_legacy(self):
        api=FakeAPI({self.base:{"type":"qemu"},self.base+1:{"type":"lxc"}},hidden=[self.base+2])
        LegacyVMID.objects.create(vmid=self.base+3,owner="Legacy")
        a=svc.reserve(self.user,self.group.pk,req_data(),api)
        b=svc.reserve(self.user,self.group.pk,req_data(vm_name="another-vm"),api)
        self.assertEqual(a.vmid,self.base+4)
        self.assertEqual(b.vmid,self.base+5)
        self.assertEqual(Event.objects.count(),2)
    def test_idempotent_request(self):
        data=req_data()
        a=svc.reserve(self.user,self.group.pk,data,FakeAPI())
        b=svc.reserve(self.user,self.group.pk,data,FakeAPI())
        self.assertEqual(a.vmid,b.vmid)
        self.assertEqual(Allocation.objects.count(),1)
        self.assertEqual(Event.objects.count(),1)
    def test_status_confirmation_and_no_reuse(self):
        a=svc.reserve(self.user,self.group.pk,req_data(),FakeAPI())
        with self.assertRaises(svc.RegistryError):
            svc.confirm(self.user,a.vmid,FakeAPI({a.vmid:{"name":"wrong","type":"qemu"}}))
        done=svc.confirm(self.user,a.vmid,FakeAPI({a.vmid:{"name":a.vm_name,"type":"qemu","node":"pve3"}}))
        self.assertEqual(done.status,Allocation.Status.CONFIRMED)
        retired=svc.retire(self.user,a.vmid,"Afsluttet")
        self.assertEqual(retired.status,Allocation.Status.RETIRED)
        b=svc.reserve(self.user,self.group.pk,req_data(vm_name="next-vm"),FakeAPI())
        self.assertEqual(b.vmid,a.vmid+1)
        self.assertEqual(a.events.count(),3)
    def test_group_capacity_and_archival(self):
        with self.assertRaises(svc.RegistryError):
            svc.reserve(self.user,self.group.pk,req_data(),FakeAPI({i:{"type":"qemu"} for i in range(self.base,self.base+99)}))
        svc.set_group_archived(self.user,self.group.pk,True)
        with self.assertRaises(svc.RegistryError): svc.reserve(self.user,self.group.pk,req_data(),FakeAPI())
        svc.set_group_archived(self.user,self.group.pk,False)
        svc.set_class_archived(self.user,self.room.pk,True)
        with self.assertRaises(svc.RegistryError): svc.reserve(self.user,self.group.pk,req_data(),FakeAPI())
    def test_api_failure_rolls_back(self):
        class BrokenAPI(FakeAPI):
            def is_available(self,vmid):
                raise AllocatorError("Unavailable")
        with self.assertRaises(AllocatorError): svc.reserve(self.user,self.group.pk,req_data(),BrokenAPI())
        self.assertEqual(Allocation.objects.count(),0)
        self.assertEqual(Event.objects.count(),0)
    def test_db_formula_constraint(self):
        a=svc.reserve(self.user,self.group.pk,req_data(),FakeAPI())
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Allocation.objects.filter(pk=a.pk).update(serial=99)

class OIDCClaimsTests(TestCase):
    def claims(self,**changes):
        return {"iss":settings.OIDC_ISSUER,"sub":"subject-01","aud":settings.OIDC_CLIENT_ID,
                "name":"Testbruger","email":"a@example.invalid",settings.OIDC_GROUP_CLAIM:[settings.OIDC_TEACHER_GROUP]}|changes
    def test_roles_fail_closed(self):
        self.assertEqual(role_for_claims(self.claims()),Identity.Role.TEACHER)
        self.assertEqual(role_for_claims(self.claims(**{settings.OIDC_GROUP_CLAIM:[settings.OIDC_ADMIN_GROUP]})),Identity.Role.ADMIN)
        self.assertEqual(role_for_claims(self.claims(**{settings.OIDC_GROUP_CLAIM:settings.OIDC_TEACHER_GROUP})),Identity.Role.DENIED)
        self.assertEqual(role_for_claims({}),Identity.Role.DENIED)
    def test_issuer_subject_audience(self):
        for changes in ({"iss":"https://other.invalid"},{"aud":"different"},{"sub":""},{"aud":[settings.OIDC_CLIENT_ID,"other"]}):
            with self.assertRaises(ValueError): verified_identity(self.claims(**changes))
        u=verified_identity(self.claims())
        self.assertEqual(verified_identity(self.claims(name="Updated")).pk,u.pk)
        self.assertNotEqual(verified_identity(self.claims(sub="other")).pk,u.pk)
    def test_role_revocation_at_relogin(self):
        u=verified_identity(self.claims())
        verified_identity(self.claims(**{settings.OIDC_GROUP_CLAIM:[]}))
        u.refresh_from_db()
        self.assertEqual(u.role,Identity.Role.DENIED)
    def test_oidc_callback_success_and_forbidden(self):
        c=Client()
        with patch("registry.auth.oauth.ucn.authorize_access_token",return_value={"id_token":"mock","userinfo":self.claims()}):
            res=c.get(reverse("oidc-callback"))
            self.assertRedirects(res,reverse("dashboard"),fetch_redirect_response=False)
            self.assertIsNotNone(c.session.get("identity_id"))
        with patch("registry.auth.oauth.ucn.authorize_access_token",return_value={"id_token":"mock","userinfo":self.claims(**{settings.OIDC_GROUP_CLAIM:[]})}):
            res=c.get(reverse("oidc-callback"))
            self.assertEqual(res.status_code,403)
            self.assertIsNone(c.session.get("identity_id"))
    def test_missing_state_rejected_by_authlib(self):
        res=Client().get(reverse("oidc-callback"),{"state":"invalid","code":"invalid"})
        self.assertEqual(res.status_code,401)
        self.assertEqual(Identity.objects.count(),0)
    def test_missing_validated_id_token(self):
        with patch("registry.auth.oauth.ucn.authorize_access_token",return_value={"access_token":"mock","userinfo":self.claims()}):
            res=Client().get(reverse("oidc-callback"))
            self.assertEqual(res.status_code,401)

class WebPermissionsTests(TestCase):
    def setUp(self):
        self.user=actor("mine")
        self.other=actor("other")
        self.admin=actor("admin",Identity.Role.ADMIN)
        self.room=svc.create_class(self.user,class_data())
        self.group=svc.add_group(self.user,self.room.pk,{"group_no":3,"name":"Gruppe 03"})
        self.item=svc.reserve(self.user,self.group.pk,req_data(),FakeAPI())
        self.client=Client()
    def test_anonymous_redirect(self):
        self.assertRedirects(self.client.get(reverse("dashboard")),reverse("login"),fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse("login")),"Log ind med UCN-konto")
    def test_owner_can_render_all_pages(self):
        sign_in(self.client,self.user)
        for url in [
            reverse("dashboard"),reverse("class-new"),reverse("class-detail",args=[self.room.pk]),
            reverse("group-detail",args=[self.group.pk]),reverse("allocations"),
            reverse("allocation-detail",args=[self.item.vmid]),
        ]:
            with self.subTest(url=url):
                res=self.client.get(url)
                self.assertEqual(res.status_code,200)
                self.assertIn("Content-Security-Policy",res.headers)
                self.assertEqual(res.headers["Cache-Control"],"no-store")
    def test_cross_class_idor_get_and_post(self):
        sign_in(self.client,self.other)
        for url in [reverse("class-detail",args=[self.room.pk]),reverse("group-detail",args=[self.group.pk]),reverse("allocation-detail",args=[self.item.vmid])]:
            self.assertEqual(self.client.get(url).status_code,404)
        for url in [reverse("reserve",args=[self.group.pk]),reverse("allocation-retire",args=[self.item.vmid]),reverse("group-new",args=[self.room.pk]),reverse("share-add",args=[self.room.pk])]:
            self.assertEqual(self.client.post(url,{}).status_code,404)
        self.assertNotContains(self.client.get(reverse("allocations")),str(self.item.vmid))
    def test_admin_can_access_and_post_requires_csrf(self):
        c=Client(enforce_csrf_checks=True)
        sign_in(c,self.admin)
        self.assertEqual(c.get(reverse("allocation-detail",args=[self.item.vmid])).status_code,200)
        self.assertEqual(c.post(reverse("allocation-retire",args=[self.item.vmid]),{"reason":"No token"}).status_code,403)
        self.assertEqual(c.get(reverse("allocation-retire",args=[self.item.vmid])).status_code,405)
    def test_expired_session(self):
        sign_in(self.client,self.user)
        session=self.client.session
        session["auth_time"]=time.time()-settings.LOGIN_MAX_AGE-1
        session.save()
        self.assertRedirects(self.client.get(reverse("dashboard")),reverse("login"),fetch_redirect_response=False)
    def test_reserve_post_and_persist(self):
        sign_in(self.client,self.user)
        with patch("registry.services.ProxmoxAPI.from_env",return_value=FakeAPI()):
            res=self.client.post(reverse("reserve",args=[self.group.pk]),req_data(vm_name="cyb-gr03-second"))
        self.assertEqual(res.status_code,302)
        self.assertEqual(Allocation.objects.count(),2)
    def test_logout_is_post_only(self):
        sign_in(self.client,self.user)
        self.assertEqual(self.client.get(reverse("logout")).status_code,405)
        self.assertEqual(self.client.post(reverse("logout")).status_code,302)
        self.assertIsNone(self.client.session.get("identity_id"))

class PostgreSQLConcurrencyTests(TransactionTestCase):
    def test_parallel_reservations_row_lock(self):
        if connection.vendor!="postgresql":
            self.skipTest("Requires PostgreSQL row-level locking")
        user=actor("parallel")
        room=svc.create_class(user,class_data())
        group=svc.add_group(user,room.pk,{"group_no":3,"name":"Gruppe 03"})
        def worker(n):
            close_old_connections()
            try:
                local=Identity.objects.get(pk=user.pk)
                return svc.reserve(local,group.pk,req_data(vm_name=f"vm-{n}"),FakeAPI()).vmid
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=8) as pool:
            result=list(pool.map(worker,range(16)))
        base=make_vmid(room.year,11,2,3,1)
        self.assertEqual(sorted(result),list(range(base,base+16)))
        self.assertEqual(Event.objects.count(),16)

class MaintenanceAndEditingTests(TestCase):
    def setUp(self):
        self.user=actor("editing")
        self.other=actor("unrelated")
        self.admin=actor("administrator",Identity.Role.ADMIN)
        self.room=svc.create_class(self.user,class_data())
        self.group=svc.add_group(self.user,self.room.pk,{"group_no":3,"name":"Gruppe 03"})
        self.item=svc.reserve(self.user,self.group.pk,req_data(),FakeAPI())
    def test_edit_assignment_preserves_id_and_history(self):
        edited=svc.update_assignment(self.user,self.item.vmid,{"owner":"Ny modtager","purpose":"Ny opgave"})
        self.assertEqual(edited.vmid,self.item.vmid)
        self.assertEqual(edited.owner,"Ny modtager")
        self.assertEqual(edited.events.first().action,"updated")
        with self.assertRaises(PermissionDenied):
            svc.update_assignment(self.other,self.item.vmid,{"owner":"Unauthorized","purpose":""})
        svc.retire(self.user,self.item.vmid,"Afsluttet")
        with self.assertRaises(svc.RegistryError):
            svc.update_assignment(self.user,self.item.vmid,{"owner":"No","purpose":""})
    def test_class_rename_does_not_change_prefix(self):
        before=self.room.prefix
        svc.rename_class(self.user,self.room.pk,"Nyt holdnavn")
        self.room.refresh_from_db()
        self.assertEqual(self.room.name,"Nyt holdnavn")
        self.assertEqual(self.room.prefix,before)
        self.assertEqual(self.item.vmid,make_vmid(self.room.year,11,2,3,1))
        with self.assertRaises(PermissionDenied):
            svc.rename_class(self.other,self.room.pk,"Forbidden")
    def test_legacy_admin_page(self):
        LegacyVMID.objects.create(vmid=261010101,owner="Legacy")
        c=Client()
        sign_in(c,self.user)
        self.assertEqual(c.get(reverse("legacy")).status_code,403)
        sign_in(c,self.admin)
        self.assertContains(c.get(reverse("legacy")),"261010101")
    def test_legacy_import_dryrun_idempotency_and_conflict(self):
        import sqlite3
        from io import StringIO
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from django.core.management import call_command, CommandError
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"old.sqlite"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE allocations (vmid INTEGER PRIMARY KEY, owner TEXT, status TEXT)")
                db.execute("INSERT INTO allocations VALUES (?,?,?)",(self.item.vmid+1,"Tidligere","retired"))
            call_command("import_legacy",str(path),dry_run=True,stdout=StringIO())
            self.assertEqual(LegacyVMID.objects.count(),0)
            call_command("import_legacy",str(path),stdout=StringIO())
            call_command("import_legacy",str(path),stdout=StringIO())
            self.assertEqual(LegacyVMID.objects.count(),1)
            self.assertEqual(svc.reserve(self.user,self.group.pk,req_data(),FakeAPI()).vmid,self.item.vmid+2)
            with sqlite3.connect(path) as db:
                db.execute("INSERT INTO allocations VALUES (?,?,?)",(self.item.vmid,"Collision","reserved"))
            with self.assertRaises(CommandError):
                call_command("import_legacy",str(path),stdout=StringIO())
            self.assertEqual(LegacyVMID.objects.count(),1)
