from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from .forms import ProjectForm, StageCompleteForm
from .models import District, Project, Remark, Stage, create_default_stages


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


class ExtendedRiskEngineTests(TestCase):
    def test_zero_owners_and_zero_compensation_do_not_divide_by_zero(self):
        project = make_project(
            start_date=date.today(),
            total_owners=0,
            owners_consented=0,
            compensation_total=Decimal("0.00"),
            compensation_paid=Decimal("0.00"),
        )
        self.assertEqual(project.non_consent_share(), 0.0)
        self.assertEqual(project.compensation_pending_share(), 0.0)
        self.assertEqual(project.risk_score, 0)

    def test_no_completed_stages_late_share_is_zero(self):
        project = make_project(start_date=date.today())
        self.assertEqual(project.late_stage_share(), 0.0)

    def test_all_completed_stages_have_zero_overdue(self):
        project = make_project(start_date=date.today() - timedelta(days=400))
        for stage in project.stages.all():
            stage.actual_date = stage.planned_date
            stage.save()
        self.assertIsNone(project.current_stage())
        self.assertEqual(project.overdue_days(), 0)
        self.assertEqual(project.risk_score, 0)

    def test_maximum_risk_project_scores_100(self):
        project = make_project(
            start_date=date.today() - timedelta(days=400),
            total_owners=100,
            owners_consented=0,
            compensation_total=Decimal("10.00"),
            compensation_paid=Decimal("0.00"),
            has_litigation=True,
        )
        # Mark first stage late so late_stage_share == 1.0 (20 pts)
        first = project.stages.first()
        first.actual_date = first.planned_date + timedelta(days=5)
        first.save()
        self.assertEqual(project.risk_score, 100)
        self.assertEqual(project.risk_level, "High")

    def test_risk_level_boundaries(self):
        # 33 -> Low, 34 -> Medium, 66 -> Medium, 67 -> High
        p = make_project(start_date=date.today())
        for score, expected in [(33, "Low"), (34, "Medium"), (66, "Medium"), (67, "High")]:
            p._risk_override = score
            # Test actual threshold logic via controlled factors:
            # 15 (litigation) + 18 (consent) = 33; 15 + 19 = 34; etc.
            p.has_litigation = True
            p.total_owners = 100
            if score == 33:
                p.owners_consented = 10  # 0.9 * 20 = 18 -> 15 + 18 = 33
                p.compensation_paid = p.compensation_total
            elif score == 34:
                p.owners_consented = 5   # 0.95 * 20 = 19 -> 15 + 19 = 34
                p.compensation_paid = p.compensation_total
            elif score == 66:
                # 15 (lit) + 20 (consent) + 15 (comp) + 16 (overdue 48/90*30) = 66
                p.owners_consented = 0
                p.compensation_paid = Decimal("0.00")
                p.start_date = date.today() - timedelta(days=30 + 48)
                p.stages.filter(order=1).update(planned_date=date.today() - timedelta(days=48))
            elif score == 67:
                p.owners_consented = 0
                p.compensation_paid = Decimal("0.00")
                p.stages.filter(order=1).update(planned_date=date.today() - timedelta(days=51))
            self.assertEqual(p.risk_score, score)
            self.assertEqual(p.risk_level, expected)


class ExtendedValidationAndStageTests(TestCase):
    def test_negative_compensation_rejected_by_form_and_model(self):
        district = District.objects.create(name="Pune", state="Maharashtra", code="MH02")
        form = ProjectForm({
            "title": "Neg Test", "district": district.pk, "project_type": "road",
            "start_date": "2026-01-01", "total_owners": 10, "owners_consented": 5,
            "compensation_total": "-5.00", "compensation_paid": "0.00",
        })
        self.assertFalse(form.is_valid())
        p = Project(
            title="Neg Model", district=district, project_type="road",
            start_date=date(2026, 1, 1), total_owners=10, owners_consented=12,
            compensation_total=Decimal("-1.00"), compensation_paid=Decimal("0.00"),
        )
        with self.assertRaises(ValidationError):
            p.full_clean()

    def test_missing_required_fields_rejected(self):
        form = ProjectForm({})
        self.assertFalse(form.is_valid())
        self.assertIn("title", form.errors)
        self.assertIn("district", form.errors)

    def test_stage_complete_form_rejects_date_before_project_start(self):
        project = make_project(start_date=date.today() - timedelta(days=10))
        form = StageCompleteForm(
            {"actual_date": (date.today() - timedelta(days=20)).isoformat()},
            project=project,
        )
        self.assertFalse(form.is_valid())

    def test_duplicate_stages_prevented(self):
        project = make_project()
        create_default_stages(project)
        self.assertEqual(project.stages.count(), 7)
        self.assertEqual(list(project.stages.values_list("order", flat=True)), [1, 2, 3, 4, 5, 6, 7])


class ExtendedSecurityAndDashboardTests(TestCase):
    def setUp(self):
        self.project = make_project(
            title="Canal Alpha",
            start_date=date.today() - timedelta(days=400),
            owners_consented=20,
            compensation_paid=Decimal("1.00"),
            has_litigation=True,
        )
        self.admin = User.objects.create_superuser("adm", "adm@example.com", "pw12345!")
        self.officer = User.objects.create_user("off2", password="pw12345!")
        group = Group.objects.create(name="Officers")
        group.permissions.set(Permission.objects.filter(
            codename__in=["add_project", "change_project", "view_project", "add_remark", "change_stage"]
        ))
        self.officer.groups.add(group)
        self.viewer = User.objects.create_user("view2", password="pw12345!")

    def test_viewer_blocked_from_all_write_endpoints(self):
        self.client.login(username="view2", password="pw12345!")
        stage = self.project.stages.first()
        self.assertEqual(self.client.get(reverse("project_edit", args=[self.project.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("remark_add", args=[self.project.pk]), {"text": "hi"}).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("stage_complete", args=[stage.pk]), {"actual_date": date.today().isoformat()}).status_code,
            403,
        )

    def test_admin_access_restricted_to_staff(self):
        self.client.login(username="off2", password="pw12345!")
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 302)
        self.client.login(username="adm", password="pw12345!")
        self.assertEqual(self.client.get("/admin/").status_code, 200)

    def test_sequential_stage_completion_enforced(self):
        self.client.login(username="off2", password="pw12345!")
        stage2 = self.project.stages.get(order=2)
        self.client.post(reverse("stage_complete", args=[stage2.pk]), {"actual_date": date.today().isoformat()})
        stage2.refresh_from_db()
        self.assertIsNone(stage2.actual_date)

        stage1 = self.project.stages.get(order=1)
        self.client.post(reverse("stage_complete", args=[stage1.pk]), {"actual_date": date.today().isoformat()})
        stage1.refresh_from_db()
        self.assertEqual(stage1.actual_date, date.today())

    def test_dashboard_kpis_and_filtering_handle_edge_cases(self):
        self.client.login(username="view2", password="pw12345!")
        resp = self.client.get(reverse("dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["total"], 1)
        self.assertEqual(resp.context["high"], 1)

        # Non-numeric district filter should not 500
        resp_filter = self.client.get(reverse("project_list"), {"district": "invalid", "q": "Canal", "level": "High"})
        self.assertEqual(resp_filter.status_code, 200)
        self.assertEqual(len(resp_filter.context["projects"]), 1)

        # Tampered last_district cookie should not 500
        self.client.cookies["last_district"] = "bad!cookie"
        resp_dist = self.client.get("/district/PB01/")
        self.assertEqual(resp_dist.status_code, 200)
        self.assertIsNone(resp_dist.context["last_district"])


class RegistrationTests(TestCase):
    def setUp(self):
        self.project = make_project()

    def _valid_payload(self, **overrides):
        data = {
            "username": "newviewer",
            "email": "newviewer@example.com",
            "password1": "StrongPass!987",
            "password2": "StrongPass!987",
        }
        data.update(overrides)
        return data

    def test_register_page_get(self):
        resp = self.client.get(reverse("register"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Create account")
        self.assertContains(resp, reverse("login"))

    def test_successful_registration_assigns_viewer_and_auto_logins_to_dashboard(self):
        resp = self.client.post(reverse("register"), self._valid_payload(), follow=True)
        self.assertRedirects(resp, reverse("dashboard"))
        self.assertContains(resp, "Account created!")
        self.assertTrue(resp.context["user"].is_authenticated)

        user = User.objects.get(username="newviewer")
        self.assertEqual(user.email, "newviewer@example.com")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.has_usable_password())
        self.assertNotEqual(user.password, "StrongPass!987")
        self.assertTrue(user.check_password("StrongPass!987"))
        self.assertEqual(list(user.groups.values_list("name", flat=True)), ["Viewers"])

    def test_duplicate_username_rejected(self):
        User.objects.create_user("newviewer", password="pw12345!")
        resp = self.client.post(reverse("register"), self._valid_payload())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(User.objects.filter(username="newviewer").count(), 1)

    def test_invalid_email_rejected(self):
        resp = self.client.post(reverse("register"), self._valid_payload(email="not-an-email"))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="newviewer").exists())

    def test_weak_password_rejected(self):
        resp = self.client.post(reverse("register"), self._valid_payload(password1="12345", password2="12345"))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="newviewer").exists())

    def test_password_mismatch_rejected(self):
        resp = self.client.post(reverse("register"), self._valid_payload(password2="DifferentPass!987"))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="newviewer").exists())

    def test_no_privilege_escalation_via_post_data(self):
        officers, _ = Group.objects.get_or_create(name="Officers")
        payload = self._valid_payload(
            is_staff="True",
            is_superuser="True",
            groups=str(officers.pk),
            role="Admin",
        )
        resp = self.client.post(reverse("register"), payload)
        self.assertRedirects(resp, reverse("dashboard"))

        user = User.objects.get(username="newviewer")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(list(user.groups.values_list("name", flat=True)), ["Viewers"])

    def test_registered_viewer_blocked_from_officer_and_admin_actions(self):
        self.client.post(reverse("register"), self._valid_payload())
        # Already auto-logged in after registration
        stage = self.project.stages.first()
        self.assertEqual(self.client.get(reverse("project_add")).status_code, 403)
        self.assertEqual(self.client.get(reverse("project_edit", args=[self.project.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("remark_add", args=[self.project.pk]), {"text": "test"}).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("stage_complete", args=[stage.pk]), {"actual_date": date.today().isoformat()}).status_code,
            403,
        )
        # Admin access redirects to admin login for non-staff
        self.assertEqual(self.client.get("/admin/").status_code, 302)

    def test_full_registration_logout_and_relogin_workflow(self):
        # 1. Register -> auto-logged in and redirected to dashboard
        reg_resp = self.client.post(reverse("register"), self._valid_payload())
        self.assertRedirects(reg_resp, reverse("dashboard"))
        self.assertEqual(self.client.get(reverse("project_list")).status_code, 200)

        # 2. Logout via POST -> clears session and redirects to login
        logout_resp = self.client.post(reverse("logout"))
        self.assertRedirects(logout_resp, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

        # 3. Dashboard requires authentication after logout
        anon_dash = self.client.get(reverse("dashboard"))
        self.assertEqual(anon_dash.status_code, 302)
        self.assertIn(reverse("login"), anon_dash["Location"])

        # 4. Invalid credentials rejected
        bad_login = self.client.post(reverse("login"), {"username": "newviewer", "password": "WrongPassword!"})
        self.assertEqual(bad_login.status_code, 200)
        self.assertContains(bad_login, "Wrong username or password")

        # 5. Valid credentials log in and redirect to dashboard
        good_login = self.client.post(reverse("login"), {"username": "newviewer", "password": "StrongPass!987"})
        self.assertRedirects(good_login, reverse("dashboard"))
        self.assertIn("_auth_user_id", self.client.session)
