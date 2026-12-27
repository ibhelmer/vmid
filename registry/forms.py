import uuid
from django import forms
from django.core.validators import RegexValidator
from django.utils import timezone
from .models import Identity, Allocation
from .numbering import CATEGORY_CHOICES, TEACHING

class ClassroomForm(forms.Form):
    year = forms.IntegerField(label="Oprettelsesår", min_value=2026,max_value=2099)
    education = forms.TypedChoiceField(label="Uddannelse / område", coerce=int)
    class_no = forms.IntegerField(label="Klassenummer",min_value=0,max_value=9)
    name = forms.CharField(label="Holdbetegnelse",max_length=120,widget=forms.TextInput(attrs={"placeholder":"CYB-CSD-S26"}))
    def __init__(self,*args,actor,**kwargs):
        super().__init__(*args,**kwargs)
        self.actor=actor
        self.fields["year"].initial=timezone.localdate().year
        self.fields["class_no"].initial=1
        self.fields["education"].choices=[c for c in CATEGORY_CHOICES if actor.is_admin or c[0] in TEACHING]
    def clean(self):
        data=super().clean()
        if not self.actor.is_admin and data.get("class_no")==0:
            self.add_error("class_no","Underviserklasser skal have nummer 1–9.")
        if data.get("year",0)<timezone.localdate().year:
            self.add_error("year","Opret kun klasser for aktuelt eller fremtidigt oprettelsesår.")
        return data

class GroupForm(forms.Form):
    group_no=forms.IntegerField(label="Gruppenummer",min_value=1,max_value=98)
    name=forms.CharField(label="Gruppenavn",max_length=120,widget=forms.TextInput(attrs={"placeholder":"Projektgruppe 03"}))
    def __init__(self,*args,actor,**kwargs):
        super().__init__(*args,**kwargs)
        if not actor.is_admin:
            self.fields["group_no"].max_value=89
            self.fields["group_no"].validators.append(lambda v: _check_teacher_group(v))
def _check_teacher_group(v):
    if v>89:
        raise forms.ValidationError("Gruppe 90–98 er reserveret til administrator.")

class RenameForm(forms.Form):
    name=forms.CharField(label="Nyt navn",max_length=120)

class ReserveForm(forms.Form):
    owner=forms.CharField(label="Tildelt til",max_length=200)
    vm_name=forms.CharField(label="VM-/CT-navn",max_length=120,validators=[RegexValidator(
        r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$",
        "Brug et gyldigt værtsnavn uden mellemrum, fx cyb-s26-gr03-kali.")])
    kind=forms.ChoiceField(label="Type",choices=Allocation.Kind.choices)
    purpose=forms.CharField(label="Formål",max_length=500,required=False,widget=forms.Textarea(attrs={"rows":3}))
    request_id=forms.UUIDField(widget=forms.HiddenInput,initial=uuid.uuid4)

class RetireForm(forms.Form):
    reason=forms.CharField(label="Begrundelse",max_length=500,widget=forms.Textarea(attrs={"rows":3}))

class ShareForm(forms.Form):
    teacher=forms.ModelChoiceField(label="Medunderviser",queryset=Identity.objects.none())
    def __init__(self,*args,room,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["teacher"].queryset=Identity.objects.filter(role=Identity.Role.TEACHER).exclude(pk=room.owner_id).exclude(pk__in=room.teachers.values("pk"))

class TransferForm(forms.Form):
    teacher=forms.ModelChoiceField(label="Ny klasseansvarlig",queryset=Identity.objects.none())
    def __init__(self,*args,room,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["teacher"].queryset=Identity.objects.filter(role__in=[Identity.Role.TEACHER,Identity.Role.ADMIN]).exclude(pk=room.owner_id)

class AllocationEditForm(forms.Form):
    owner=forms.CharField(label="Tildelt til",max_length=200)
    purpose=forms.CharField(label="Formål",max_length=500,required=False,widget=forms.Textarea(attrs={"rows":3}))
