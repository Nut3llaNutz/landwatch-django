from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

# Illustrative 7 legal stages every project goes through, with default day offsets
# (from the project start date) by which each stage is expected to finish.
# Override via settings.LANDWATCH_STAGE_PLAN if needed.
STAGE_PLAN = [
    ("Social Impact Assessment", 30),
    ("Preliminary Notification", 75),
    ("Objections & Hearing", 120),
    ("Final Declaration", 180),
    ("Compensation Award", 240),
    ("Compensation Payment", 300),
    ("Possession of Land", 360),
]


def get_stage_plan():
    """Return configured stage plan or the default 7-stage plan."""
    return getattr(settings, "LANDWATCH_STAGE_PLAN", STAGE_PLAN)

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
    compensation_total = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.00"))], help_text="in ₹ crore"
    )
    compensation_paid = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0.00"))], help_text="in ₹ crore"
    )
    has_litigation = models.BooleanField(default=False, help_text="Is there a court case?")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def clean(self):
        errors = {}
        if self.total_owners is not None and self.owners_consented is not None:
            if self.owners_consented > self.total_owners:
                errors["owners_consented"] = "Consented owners cannot be more than total owners."
        if self.compensation_total is not None and self.compensation_total < 0:
            errors["compensation_total"] = "Total compensation cannot be negative."
        if self.compensation_paid is not None and self.compensation_paid < 0:
            errors["compensation_paid"] = "Compensation paid cannot be negative."
        if (
            self.compensation_total is not None
            and self.compensation_paid is not None
            and self.compensation_paid > self.compensation_total
        ):
            errors["compensation_paid"] = "Compensation paid cannot exceed the total compensation."
        if errors:
            raise ValidationError(errors)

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
        share = sum(1 for s in done if s.actual_date > s.planned_date) / len(done)
        return min(1.0, max(0.0, share))

    def non_consent_share(self):
        if not self.total_owners or self.total_owners <= 0:
            return 0.0
        consented = max(0, self.owners_consented or 0)
        share = max(0, self.total_owners - consented) / self.total_owners
        return min(1.0, max(0.0, share))

    def compensation_pending_share(self):
        if not self.compensation_total or self.compensation_total <= 0:
            return 0.0
        paid = max(Decimal("0.00"), self.compensation_paid or Decimal("0.00"))
        share = float(max(Decimal("0.00"), self.compensation_total - paid) / self.compensation_total)
        return min(1.0, max(0.0, share))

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
        total = round(sum(r["points"] for r in self.risk_breakdown()))
        return max(0, min(100, total))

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
        constraints = [
            models.UniqueConstraint(fields=["project", "order"], name="unique_stage_order_per_project"),
        ]

    def clean(self):
        if self.actual_date:
            if self.actual_date > date.today():
                raise ValidationError({"actual_date": "Completion date cannot be in the future."})
            if self.project_id and self.actual_date < self.project.start_date:
                raise ValidationError({"actual_date": "Completion date cannot be earlier than project start date."})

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
    """Create the default stages for a project idempotently, based on its start date."""
    for order, (name, days) in enumerate(get_stage_plan(), start=1):
        Stage.objects.get_or_create(
            project=project,
            order=order,
            defaults={
                "name": name,
                "planned_date": project.start_date + timedelta(days=days),
            },
        )
