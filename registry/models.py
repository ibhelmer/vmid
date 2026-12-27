import uuid
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.core.validators import MinValueValidator, MaxValueValidator
from .numbering import CATEGORY_CHOICES, category_short, make_vmid

class Identity(models.Model):
    class Role(models.TextChoices):
        TEACHER = "teacher", "Underviser"
        ADMIN = "admin", "Administrator"
        DENIED = "denied", "Ingen adgang"
    issuer = models.CharField(max_length=350)
    subject = models.CharField(max_length=255)
    name = models.CharField(max_length=200)
    email = models.EmailField(blank=True, max_length=254)
    role = models.CharField(max_length=12, choices=Role.choices, default=Role.DENIED)
    last_login = models.DateTimeField(null=True, blank=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["issuer", "subject"], name="unique_oidc_identity")]
        ordering = ["name", "id"]
    def __str__(self):
        return f"{self.name} ({self.email})" if self.email else self.name
    @property
    def is_admin(self):
        return self.role == self.Role.ADMIN

class Classroom(models.Model):
    year = models.PositiveSmallIntegerField(validators=[MinValueValidator(2026), MaxValueValidator(2099)])
    education = models.PositiveSmallIntegerField(choices=CATEGORY_CHOICES)
    class_no = models.PositiveSmallIntegerField(validators=[MaxValueValidator(9)])
    name = models.CharField(max_length=120)
    owner = models.ForeignKey(Identity, on_delete=models.PROTECT, related_name="owned_classes")
    teachers = models.ManyToManyField(Identity, related_name="shared_classes", blank=True)
    archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["year", "education", "class_no"], name="unique_class_number"),
            models.UniqueConstraint(Lower("name"), "year", "education", name="unique_class_name"),
            models.CheckConstraint(condition=Q(year__range=(2026,2099), class_no__range=(0,9)), name="class_ranges"),
            models.CheckConstraint(condition=Q(education__in=[k for k,_ in CATEGORY_CHOICES]), name="class_education_valid"),
        ]
        ordering = ["-year", "education", "class_no"]
    @property
    def category(self):
        return category_short(self.education)
    @property
    def prefix(self):
        return f"{self.year%100:02d}{self.education:02d}{self.class_no}"
    def __str__(self):
        return self.name

class ProjectGroup(models.Model):
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT, related_name="groups")
    group_no = models.PositiveSmallIntegerField(validators=[MaxValueValidator(99)])
    name = models.CharField(max_length=120)
    archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["classroom", "group_no"], name="unique_group_number"),
            models.CheckConstraint(condition=Q(group_no__range=(0,99)), name="group_range"),
        ]
        ordering = ["group_no"]
    @property
    def code(self):
        return f"{self.group_no:02d}"
    @property
    def prefix(self):
        return f"{self.classroom.prefix}{self.code}"
    def __str__(self):
        return f"{self.classroom.name} / {self.code} – {self.name}"

class Allocation(models.Model):
    class Status(models.TextChoices):
        RESERVED = "reserved", "Reserveret"
        CONFIRMED = "confirmed", "Bekræftet"
        RETIRED = "retired", "Afsluttet"
    class Kind(models.TextChoices):
        QEMU = "qemu", "QEMU/KVM"
        LXC = "lxc", "LXC"
    vmid = models.PositiveIntegerField(primary_key=True)
    group = models.ForeignKey(ProjectGroup, related_name="allocations", on_delete=models.PROTECT)
    year = models.PositiveSmallIntegerField()
    education = models.PositiveSmallIntegerField(choices=CATEGORY_CHOICES)
    class_no = models.PositiveSmallIntegerField()
    group_no = models.PositiveSmallIntegerField()
    serial = models.PositiveSmallIntegerField()
    request_id = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)
    owner = models.CharField(max_length=200)
    assigned_by = models.ForeignKey(Identity, on_delete=models.PROTECT, related_name="assignments")
    vm_name = models.CharField(max_length=120)
    purpose = models.CharField(max_length=500, blank=True)
    kind = models.CharField(max_length=4, choices=Kind.choices, default=Kind.QEMU)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RESERVED)
    assigned_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)
    retire_reason = models.CharField(max_length=500, blank=True)
    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["group","serial"], name="unique_group_serial"),
            models.CheckConstraint(condition=Q(year__range=(2026,2099), class_no__range=(0,9),
                  group_no__range=(0,99), serial__range=(1,99)), name="allocation_ranges"),
            models.CheckConstraint(condition=Q(education__in=[k for k,_ in CATEGORY_CHOICES]), name="allocation_education_valid"),
            models.CheckConstraint(condition=Q(vmid=(F("year") % 100)*10000000 + F("education")*100000 + F("class_no")*10000 + F("group_no")*100 + F("serial")), name="vmid_matches_fields"),
            models.CheckConstraint(condition=Q(class_no__gt=0) | Q(group_no=0), name="classless_group_zero"),
            models.CheckConstraint(condition=Q(status__in=["reserved","confirmed","retired"], kind__in=["qemu","lxc"]), name="allocation_status_kind"),
        ]
        ordering = ["-assigned_at", "-vmid"]
    def __str__(self):
        return str(self.vmid)

class Event(models.Model):
    allocation = models.ForeignKey(Allocation, related_name="events", on_delete=models.PROTECT)
    actor = models.ForeignKey(Identity, on_delete=models.PROTECT)
    action = models.CharField(max_length=24)
    detail = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ["-created_at", "-id"]

class LegacyVMID(models.Model):
    """Permanent exclusions imported from a previous SQLite/legacy registry."""
    vmid = models.PositiveIntegerField(primary_key=True, validators=[MinValueValidator(100), MaxValueValidator(999999999)])
    owner = models.CharField(max_length=200, blank=True)
    note = models.CharField(max_length=500, blank=True)
    imported_at = models.DateTimeField(auto_now_add=True)
