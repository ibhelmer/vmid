"""Import old CLI reservations as permanently excluded VMIDs (offline maintenance)."""
import sqlite3
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from registry.models import Allocation, LegacyVMID

class Command(BaseCommand):
    help = "Import old ucncloud_vmid.py SQLite allocations as immutable legacy exclusions."
    def add_arguments(self, parser):
        parser.add_argument("sqlite_file")
        parser.add_argument("--dry-run", action="store_true")
    @transaction.atomic
    def handle(self, *args, **opts):
        path=Path(opts["sqlite_file"]).expanduser().resolve()
        if not path.is_file():
            raise CommandError("SQLite file not found.")
        try:
            with sqlite3.connect(path.as_uri()+"?mode=ro",uri=True) as db:
                rows=list(db.execute("SELECT vmid,owner,status FROM allocations ORDER BY vmid"))
        except sqlite3.Error as exc:
            raise CommandError("Not a compatible CLI SQLite registry.") from exc
        imported=0
        skipped=0
        for vmid,owner,status in rows:
            if type(vmid) is not int or not 100<=vmid<=999999999:
                raise CommandError("Invalid legacy VMID; entire import rolled back.")
            if Allocation.objects.filter(pk=vmid).exists():
                raise CommandError(f"VMID {vmid} already exists in web register; entire import rolled back.")
            if LegacyVMID.objects.filter(pk=vmid).exists():
                skipped+=1
                continue
            LegacyVMID.objects.create(vmid=vmid,owner=str(owner or "")[:200],
                                      note=f"CLI SQLite import; original status: {status}"[:500])
            imported+=1
        if opts["dry_run"]:
            transaction.set_rollback(True)
        self.stdout.write(self.style.SUCCESS(
            f"{'DRY RUN: ' if opts['dry_run'] else ''}{imported} imported, {skipped} previously excluded."))
