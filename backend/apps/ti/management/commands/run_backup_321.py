from django.core.management.base import BaseCommand
from apps.ti.continuity import run_321_backup, verify_and_dry_run_restore


class Command(BaseCommand):
    help = 'Ejecuta respaldo cifrado (Fernet + SHA-256) Regla 3-2-1 con verificación o restauración opcional'

    def add_arguments(self, parser):
        parser.add_argument('--tipo', default='COMPLETO', choices=['COMPLETO', 'INCREMENTAL', 'DIFERENCIAL'])
        parser.add_argument('--verify', action='store_true', help='Valida SHA-256, Fernet y deserialización tras respaldar')
        parser.add_argument('--restore', type=int, default=None, help='Restaura realmente en BD el backup con el ID indicado')

    def handle(self, *args, **options):
        if options.get('restore'):
            res = verify_and_dry_run_restore(backup_id=options['restore'], apply_restore=True)
            if res.get('success'):
                self.stdout.write(self.style.SUCCESS(
                    f"Restauración real OK ({res['codigo']}): {res['registros_restaurados']} registros guardados en BD en {res['tiempo_seg']}s."
                ))
            else:
                self.stdout.write(self.style.ERROR(f"Error en restauración: {res.get('error')}"))
            return

        tipo = options['tipo']
        record = run_321_backup(backup_type=tipo)
        self.stdout.write(self.style.SUCCESS(
            f"Respaldo {record.tipo} generado: {record.codigo} ({record.registros_respaldados} registros, "
            f"{round(record.tamano_bytes / 1024, 1)} KB) | SHA-256: {record.checksum_sha256[:16]}... | "
            f"Medio 2 distinto={record.medio_secundario_distinto} | Offsite externo={record.offsite_externo_real}"
        ))
        if options.get('verify'):
            res = verify_and_dry_run_restore(record.id, apply_restore=False)
            if res.get('success'):
                self.stdout.write(self.style.SUCCESS(
                    f"Verificación SHA-256 + Fernet OK: {res['registros_validados']} registros válidos en {res['tiempo_seg']}s."
                ))
            else:
                self.stdout.write(self.style.ERROR(f"Error en verificación: {res.get('error')}"))
