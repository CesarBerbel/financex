from datetime import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from finances.services import update_overdue_financial_movements


class Command(BaseCommand):
    help = "Atualiza transacoes financeiras pendentes que ficaram atrasadas."

    def add_arguments(self, parser):
        parser.add_argument(
            "--date",
            help="Data de referencia no formato YYYY-MM-DD. Por padrao usa a data local atual.",
        )

    def handle(self, *args, **options):
        reference_date = timezone.localdate()
        if options["date"]:
            reference_date = datetime.strptime(options["date"], "%Y-%m-%d").date()

        updated_count = update_overdue_financial_movements(reference_date=reference_date)
        self.stdout.write(
            self.style.SUCCESS(
                f"{updated_count} transacao(s) pendente(s) marcada(s) como atrasada(s)."
            )
        )
