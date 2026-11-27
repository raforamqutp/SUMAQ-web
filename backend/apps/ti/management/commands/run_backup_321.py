from django.core.management.base import BaseCommand
from apps.ti.continuity import run_321_backup, verify_and_dry_run_restore
from apps.ti.models import ContinuityBackupRecord


class Command(BaseCommand):
    help = 'Ejecuta respaldo cifrado Regla 3-2-1 con verificación SHA-256 y dry-run restore opcional'

    def add_arguments(self, parser):
        parser.add_argument('--tipo', default='COMPLETO', choices=['COMPLETO', 'INCREMENTAL', 'DIFERENCIAL'])
        parser.add_argument('--verify', action='store_true', help='Valida SHA-256 y ejecuta dry-run restore tras respaldar')

    def handle(self, *args, **options):
        tipo = options['tipo']
        record = run_321_backup(backup_type=tipo)
        self.stdout.write(self.style.SUCCESS(
            f'Respaldo 3-2-1 generado: {record.codigo} ({record.archivo_nombre}) | SHA-256: {record.checksum_sha256[:16]}...'
        ))
        if options.get('verify'):
            res = verify_and_dry_run_restore(record.id)
            if res.get('success'):
                self.stdout.write(self.style.SUCCESS(
                    f'Dry-run restore OK: {res.get("registros_validados")} registros validados.'
                ))
            else:
                self.stdout.write(self.style.ERROR(f'Error en verificación: {res.get("error")}'))
