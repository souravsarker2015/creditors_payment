"""manage.py two_step_off <username or email> — on the server, for someone locked out: phone lost, recovery codes too,
and no other admin to press "Reset two-step sign-in"."""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from apps.accounts.models import TwoFactor


class Command(BaseCommand):
    help = "Turns off two-step sign-in for one person, who can then sign in with the password."

    def add_arguments(self, parser):
        parser.add_argument("who", help="username or email")

    def handle(self, *args, who, **options):
        User = get_user_model()
        people = list(User.objects.filter(username=who)[:1]) or list(User.objects.filter(Q(email__iexact=who))[:2] if "@" in who else [])
        if len(people) != 1:
            raise CommandError("No such person." if not people else "Two accounts have this email: give the username.")
        gone, _by = TwoFactor.objects.filter(user=people[0]).delete()
        name = people[0].get_username()
        self.stdout.write(f"Two-step sign-in is off for {name}." if gone else f"Two-step sign-in wasn't on for {name}.")
