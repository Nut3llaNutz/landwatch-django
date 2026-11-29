from datetime import date, timedelta

from django.conf import settings
from django.db import models

# The 7 stages every project goes through, with the number of days
# (from the project start date) by which each stage SHOULD be finished.
STAGE_PLAN = [
    ("Social Impact Assessment", 30),
    ("Preliminary Notification", 75),
    ("Objections & Hearing", 120),
    ("Final Declaration", 180),
    ("Compensation Award", 240),
    ("Compensation Payment", 300),
    ("Possession of Land", 360),
]

# Maximum points each risk factor can add (they total 100).
WEIGHTS = {
    "overdue": 30,        # current stage is past its planned date
    "late": 20,           # share of finished stages that were completed late
    "consent": 20,        # landowners who have not given consent
    "compensation": 15,   # compensation still unpaid
    "litigation": 15,     # court case on the project
}
OVERDUE_FULL_DAYS = 90    # 90+ days overdue earns the full 30 points


class District(models.Model):
    name = models.CharField(max_length=80)
    state = models.CharField(max_length=80)
    code = models.CharField(max_length=4, unique=True, help_text="e.g. PB01")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.code})"


class Project(models.Model):
    TYPE_CHOICES = [
        ("road", "Rural Road"),
        ("canal", "Irrigation Canal"),
        ("housing", "Rural Housing"),
        ("health", "Health Centre"),
        ("market", "Market / Warehouse"),
        ("school", "School"),
    ]

    title = models.CharField(max_length=150)
    district = models.ForeignKey(District, on_delete=models.CASCADE, related_name="projects")
    project_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    start_date = models.DateField()
    total_owners = models.PositiveIntegerField(help_text="Total landowners affected")
    owners_consented = models.PositiveIntegerField(default=0)
    compensation_total = models.DecimalField(max_digits=10, decimal_places=2, help_text="in ₹ crore")
    compensation_paid = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="in ₹ crore")
    has_litigation = models.BooleanField(default=False, help_text="Is there a court case?")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    # ---------- stage helpers ----------
    def current_stage(self):
        """First stage that has not been completed yet (None if all done)."""
        for stage in self.stages.all():
            if stage.actual_date is None:
                return stage
        return None

    def stages_done(self):
        return sum(1 for s in self.stages.all() if s.actual_date)

    def progress_percent(self):
        total = len(self.stages.all())
        return round(100 * self.stages_done() / total) if total else 0

    def overdue_days(self, today=None):
        today = today or date.today()
        stage = self.current_stage()
        if stage and stage.planned_date < today:
            return (today - stage.planned_date).days
        return 0

    # ---------- simple ratios ----------
    def late_stage_share(self):
        done = [s for s in self.stages.all() if s.actual_date]
        if not done:
            return 0.0
        return sum(1 for s in done if s.actual_date > s.planned_date) / len(done)

    def non_consent_share(self):
        if not self.total_owners:
            return 0.0
        return max(0, self.total_owners - self.owners_consented) / self.total_owners

    def compensation_pending_share(self):
        if not self.compensation_total:
            return 0.0
        return float(max(0, self.compensation_total - self.compensation_paid) / self.compensation_total)

    # ---------- the risk score (rule-based, fully explainable) ----------
    def risk_breakdown(self, today=None):
        """List of dicts: one per factor, with the points it contributes."""
        overdue = self.overdue_days(today)
        rows = [
            ("Current stage overdue", WEIGHTS["overdue"],
             min(1, overdue / OVERDUE_FULL_DAYS), f"{overdue} days past planned date"),
            ("Stages finished late", WEIGHTS["late"],
             self.late_stage_share(), f"{round(self.late_stage_share() * 100)}% of finished stages"),
            ("Owners not consented", WEIGHTS["consent"],
             self.non_consent_share(), f"{round(self.non_consent_share() * 100)}% of owners"),
            ("Compensation unpaid", WEIGHTS["compensation"],
             self.compensation_pending_share(), f"{round(self.compensation_pending_share() * 100)}% pending"),
            ("Litigation", WEIGHTS["litigation"],
             1 if self.has_litigation else 0, "Court case active" if self.has_litigation else "No court case"),
        ]
        return [
            {"label": label, "max": mx, "points": round(mx * share, 1), "detail": detail}
            for label, mx, share, detail in rows
        ]

    @property
    def risk_score(self):
        return round(sum(r["points"] for r in self.risk_breakdown()))

    @property
    def risk_level(self):
        score = self.risk_score
        if score >= 67:
            return "High"
        if score >= 34:
            return "Medium"
        return "Low"

    @property
    def risk_class(self):
        """Bootstrap colour name for the badge."""
        return {"High": "danger", "Medium": "warning", "Low": "success"}[self.risk_level]


class Stage(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="stages")
    name = models.CharField(max_length=80)
    order = models.PositiveSmallIntegerField()
    planned_date = models.DateField()
    actual_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return f"{self.project.title} – {self.name}"

    @property
    def is_late(self):
        end = self.actual_date or date.today()
        return end > self.planned_date


class Remark(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="remarks")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Remark by {self.author} on {self.project}"


def create_default_stages(project):
    """Create the 7 stages for a new project, based on its start date."""
    for order, (name, days) in enumerate(STAGE_PLAN, start=1):
        Stage.objects.create(project=project, name=name, order=order,
                             planned_date=project.start_date + timedelta(days=days))
