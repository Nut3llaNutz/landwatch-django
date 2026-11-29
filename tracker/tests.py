from datetime import date, timedelta

from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase, override_settings
from django.urls import reverse

from .forms import ProjectForm
from .models import District, Project, Stage, create_default_stages


def make_project(**overrides):
    district = District.objects.get_or_create(name="Ludhiana", state="Punjab", code="PB01")[0]
    data = dict(title="Test Road", district=district, project_type="road",
                start_date=date.today() - timedelta(days=100), total_owners=100,
                owners_consented=100, compensation_total=10, compensation_paid=10, has_litigation=False)
    data.update(overrides)
    project = Project.objects.create(**data)
    create_default_stages(project)
    return project


class RiskScoreTests(TestCase):
    def test_healthy_project_is_low_risk(self):
        project = make_project()
        for stage in project.stages.filter(planned_date__lt=date.today()):
            stage.actual_date = stage.planned_date
            stage.save()
        self.assertEqual(project.risk_level, "Low")
        self.assertEqual(project.risk_score, 0)

    def test_troubled_project_is_high_risk(self):
        project = make_project(start_date=date.today() - timedelta(days=400), owners_consented=30,
                               compensation_paid=1, has_litigation=True)
        self.assertEqual(project.risk_level, "High")
        self.assertGreaterEqual(project.risk_score, 67)

    def test_breakdown_adds_up_to_score(self):
        project = make_project(owners_consented=50, has_litigation=True)
        total = sum(r["points"] for r in project.risk_breakdown())
        self.assertEqual(project.risk_score, round(total))

    def test_score_never_above_100(self):
        project = make_project(start_date=date.today() - timedelta(days=900), owners_consented=0,
                               compensation_paid=0, has_litigation=True)
        self.assertLessEqual(project.risk_score, 100)

    def test_seven_stages_created(self):
        self.assertEqual(make_project().stages.count(), 7)


class FormTests(TestCase):
    def valid_data(self):
        district = District.objects.create(name="Jaipur", state="Rajasthan", code="RJ01")
        return {"title": "X", "district": district.pk, "project_type": "road", "start_date": "2026-01-01",
                "total_owners": 10, "owners_consented": 5, "compensation_total": "5", "compensation_paid": "1"}

    def test_valid_form(self):
        self.assertTrue(ProjectForm(self.valid_data()).is_valid())

    def test_consented_cannot_exceed_total(self):
        data = self.valid_data(); data["owners_consented"] = 50
        self.assertFalse(ProjectForm(data).is_valid())

    def test_paid_cannot_exceed_total(self):
        data = self.valid_data(); data["compensation_paid"] = "9"
        self.assertFalse(ProjectForm(data).is_valid())


class ViewTests(TestCase):
    def setUp(self):
        self.project = make_project()
        self.officer = User.objects.create_user("off", password="pw12345!")
        group = Group.objects.create(name="Officers")
        group.permissions.set(Permission.objects.filter(codename__in=["add_project", "change_project", "change_stage"]))
        self.officer.groups.add(group)
        self.viewer = User.objects.create_user("view", password="pw12345!")

    def test_login_required(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_dashboard_loads(self):
        self.client.login(username="view", password="pw12345!")
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)

    def test_viewer_cannot_add_project(self):
        self.client.login(username="view", password="pw12345!")
        self.assertEqual(self.client.get(reverse("project_add")).status_code, 403)

    def test_officer_can_add_project_and_is_redirected(self):
        self.client.login(username="off", password="pw12345!")
        response = self.client.post(reverse("project_add"), {
            "title": "New", "district": self.project.district.pk, "project_type": "canal",
            "start_date": "2026-01-01", "total_owners": 10, "owners_consented": 5,
            "compensation_total": "5", "compensation_paid": "1"})
        new = Project.objects.get(title="New")
        self.assertRedirects(response, reverse("project_detail", args=[new.pk]))
        self.assertEqual(new.stages.count(), 7)

    def test_stage_complete_rejects_future_date(self):
        self.client.login(username="off", password="pw12345!")
        stage = self.project.stages.first()
        future = (date.today() + timedelta(days=5)).isoformat()
        self.client.post(reverse("stage_complete", args=[stage.pk]), {"actual_date": future})
        stage.refresh_from_db()
        self.assertIsNone(stage.actual_date)

    def test_session_remembers_viewed_projects(self):
        self.client.login(username="view", password="pw12345!")
        self.client.get(reverse("project_detail", args=[self.project.pk]))
        self.assertEqual(self.client.session["recent_projects"], [self.project.pk])

    def test_regex_url_sets_cookie(self):
        self.client.login(username="view", password="pw12345!")
        response = self.client.get("/district/PB01/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.cookies["last_district"].value, "PB01")

    def test_bad_district_code_is_404(self):
        self.client.login(username="view", password="pw12345!")
        self.assertEqual(self.client.get("/district/ZZ99/").status_code, 404)

    @override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
    def test_custom_404_page(self):
        response = self.client.get("/no-such-page/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "That page doesn", status_code=404)
