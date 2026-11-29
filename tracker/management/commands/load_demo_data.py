import random
from datetime import date, timedelta

from django.contrib.auth.models import Group, Permission, User
from django.core.management.base import BaseCommand

from tracker.models import STAGE_PLAN, District, Project, Remark, Stage, create_default_stages

DISTRICTS = [
    ("Ludhiana", "Punjab", "PB01"), ("Jaipur", "Rajasthan", "RJ01"), ("Nashik", "Maharashtra", "MH01"),
    ("Bhopal", "Madhya Pradesh", "MP01"), ("Patna", "Bihar", "BR01"), ("Guntur", "Andhra Pradesh", "AP01"),
    ("Ranchi", "Jharkhand", "JH01"), ("Raipur", "Chhattisgarh", "CG01"),
]
TITLES = [
    ("Village Link Road Phase 2", "road"), ("Sirhind Feeder Canal Extension", "canal"),
    ("Rural Housing Cluster", "housing"), ("Primary Health Centre Block", "health"),
    ("Grain Market Yard", "market"), ("Government Senior Secondary School", "school"),
    ("Bypass Connector Road", "road"), ("Minor Irrigation Channel", "canal"),
    ("PM Awas Housing Site", "housing"), ("Community Health Centre", "health"),
    ("Cold Storage Warehouse", "market"), ("Model School Campus", "school"),
    ("Farm-to-Market Road", "road"), ("Check Dam & Canal Link", "canal"),
    ("Tribal Housing Colony", "housing"), ("Regional Mandi Complex", "market"),
]
# profile: (chance a due stage is finished, delay range in days, consent range, paid range, litigation chance)
PROFILES = {
    "good":   (0.95, (-5, 10),  (0.88, 1.0),  (0.8, 1.0), 0.0),
    "medium": (0.8,  (5, 30),   (0.7, 0.9),   (0.5, 0.85), 0.1),
    "bad":    (0.35, (45, 110), (0.3, 0.6),   (0.0, 0.3), 0.75),
}


class Command(BaseCommand):
    help = "Create demo groups, users, districts and projects."

    def handle(self, *args, **options):
        rng = random.Random(7)
        today = date.today()

        # Groups and permissions (Unit V)
        officers, _ = Group.objects.get_or_create(name="Officers")
        viewers, _ = Group.objects.get_or_create(name="Viewers")
        officers.permissions.set(Permission.objects.filter(
            codename__in=["add_project", "change_project", "view_project", "add_remark", "change_stage"]))
        viewers.permissions.set(Permission.objects.filter(codename__in=["view_project"]))

        # Users
        if not User.objects.filter(username="admin").exists():
            User.objects.create_superuser("admin", "admin@example.com", "admin12345")
        for name, group in (("officer", officers), ("viewer", viewers)):
            user, created = User.objects.get_or_create(username=name)
            if created:
                user.set_password("demo12345")
                user.save()
            user.groups.set([group])

        if Project.objects.exists():
            self.stdout.write("Projects already exist - skipping project seed.")
            return

        districts = [District.objects.get_or_create(name=n, state=s, code=c)[0] for n, s, c in DISTRICTS]
        officer = User.objects.get(username="officer")

        profile_cycle = ["good"] * 5 + ["medium"] * 5 + ["bad"] * 6
        rng.shuffle(profile_cycle)
        for (title, ptype), profile in zip(TITLES, profile_cycle):
            p_done, delay, consent, paid, lit = PROFILES[profile]
            total_owners = rng.randint(40, 400)
            comp_total = round(rng.uniform(2, 40), 2)
            project = Project.objects.create(
                title=title, district=rng.choice(districts), project_type=ptype,
                start_date=today - timedelta(days=rng.randint(150, 520)),
                total_owners=total_owners,
                owners_consented=int(total_owners * rng.uniform(*consent)),
                compensation_total=comp_total,
                compensation_paid=round(comp_total * rng.uniform(*paid), 2),
                has_litigation=rng.random() < lit, created_by=officer)
            create_default_stages(project)

            for stage in project.stages.all():          # finish stages one after the other
                if stage.planned_date > today or rng.random() > p_done:
                    break
                stage.actual_date = min(today, stage.planned_date + timedelta(days=rng.randint(*delay)))
                stage.save()

            if profile == "bad":
                Remark.objects.create(project=project, author=officer,
                                      text="Landowners are disputing the compensation rate; hearing postponed.")
        self.stdout.write(self.style.SUCCESS(
            "Demo data ready. Logins: admin/admin12345, officer/demo12345, viewer/demo12345"))
