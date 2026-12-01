import re
from collections import Counter
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login as auth_login
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import ProjectForm, RegisterForm, RemarkForm, StageCompleteForm
from .models import District, Project, Stage, create_default_stages, get_stage_plan


def _all_projects():
    """All projects with their stages loaded in one query (needed for risk scores)."""
    return Project.objects.select_related("district").prefetch_related("stages")


@login_required
def dashboard(request):
    projects = list(_all_projects())
    levels = Counter(p.risk_level for p in projects)
    top_risky = sorted(projects, key=lambda p: p.risk_score, reverse=True)[:5]

    # average risk score per district (for the bar chart)
    per_district = {}
    for p in projects:
        per_district.setdefault(p.district.name, []).append(p.risk_score)
    district_avg = {name: round(sum(v) / len(v)) for name, v in per_district.items()}

    context = {
        "total": len(projects),
        "high": levels["High"], "medium": levels["Medium"], "low": levels["Low"],
        "avg_score": round(sum(p.risk_score for p in projects) / len(projects)) if projects else 0,
        "top_risky": top_risky,
        "chart": {
            "levels": [levels["Low"], levels["Medium"], levels["High"]],
            "district_labels": list(district_avg.keys()),
            "district_values": list(district_avg.values()),
        },
    }
    return render(request, "tracker/dashboard.html", context)


@login_required
def project_list(request):
    projects = _all_projects()

    # Search / filter using GET (Unit IV)
    q = request.GET.get("q", "").strip()
    district_id = request.GET.get("district", "").strip()
    level = request.GET.get("level", "").strip()
    if q:
        projects = projects.filter(title__icontains=q)
    if district_id.isdigit():
        projects = projects.filter(district_id=int(district_id))
    else:
        district_id = ""

    projects = list(projects)
    if level in {"Low", "Medium", "High"}:  # risk level is calculated in Python, so filter it here
        projects = [p for p in projects if p.risk_level == level]
    else:
        level = ""
    projects.sort(key=lambda p: p.risk_score, reverse=True)

    return render(request, "tracker/project_list.html", {
        "projects": projects,
        "districts": District.objects.all(),
        "q": q, "district_id": district_id, "level": level,
    })


@login_required
def project_detail(request, pk):
    project = get_object_or_404(_all_projects(), pk=pk)

    # Session: remember the last 5 projects this user opened (Unit VI)
    recent = request.session.get("recent_projects", [])
    if pk in recent:
        recent.remove(pk)
    recent.insert(0, pk)
    request.session["recent_projects"] = recent[:5]

    return render(request, "tracker/project_detail.html", {
        "project": project,
        "breakdown": project.risk_breakdown(),
        "stages": project.stages.all(),
        "remarks": project.remarks.select_related("author"),
        "remark_form": RemarkForm(),
        "stage_form": StageCompleteForm(),
    })


@login_required
@permission_required("tracker.add_project", raise_exception=True)
def project_add(request):
    if request.method == "POST":
        form = ProjectForm(request.POST)
        if form.is_valid():
            project = form.save(commit=False)
            project.created_by = request.user
            project.save()
            create_default_stages(project)
            messages.success(request, "Project created with its 7 stages.")
            return redirect("project_detail", pk=project.pk)   # redirect after POST
    else:
        form = ProjectForm()
    return render(request, "tracker/project_form.html", {"form": form, "heading": "Add project"})


@login_required
@permission_required("tracker.change_project", raise_exception=True)
def project_edit(request, pk):
    project = get_object_or_404(Project, pk=pk)
    form = ProjectForm(request.POST or None, instance=project)
    if request.method == "POST" and form.is_valid():
        project = form.save()
        if "start_date" in form.changed_data:
            offsets = {order: days for order, (_, days) in enumerate(get_stage_plan(), start=1)}
            for stage in project.stages.all():
                if stage.order in offsets:
                    stage.planned_date = project.start_date + timedelta(days=offsets[stage.order])
                    stage.save(update_fields=["planned_date"])
        messages.success(request, "Project updated.")
        return redirect("project_detail", pk=pk)
    return render(request, "tracker/project_form.html", {"form": form, "heading": "Edit project"})


@login_required
@permission_required("tracker.add_remark", raise_exception=True)
@require_POST
def remark_add(request, pk):
    project = get_object_or_404(Project, pk=pk)
    form = RemarkForm(request.POST)
    if form.is_valid():
        remark = form.save(commit=False)
        remark.project, remark.author = project, request.user
        remark.save()
        messages.success(request, "Remark added.")
    else:
        messages.error(request, "Remark cannot be empty.")
    return redirect("project_detail", pk=pk)


@login_required
@permission_required("tracker.change_stage", raise_exception=True)
@require_POST
def stage_complete(request, stage_id):
    stage = get_object_or_404(Stage.objects.select_related("project"), pk=stage_id)
    if stage.actual_date is not None:
        messages.error(request, f"'{stage.name}' is already completed.")
        return redirect("project_detail", pk=stage.project_id)
    current = stage.project.current_stage()
    if current and current.pk != stage.pk:
        messages.error(request, f"Complete '{current.name}' before '{stage.name}'.")
        return redirect("project_detail", pk=stage.project_id)

    form = StageCompleteForm(request.POST, project=stage.project)
    if form.is_valid():
        stage.actual_date = form.cleaned_data["actual_date"]
        stage.save(update_fields=["actual_date"])
        messages.success(request, f"'{stage.name}' marked complete.")
    else:
        messages.error(request, "; ".join(form.errors["actual_date"]))
    return redirect("project_detail", pk=stage.project_id)


@login_required
def district_detail(request, code):
    """Reached through a regex URL such as /district/PB01/ ."""
    district = get_object_or_404(District, code=code)
    projects = sorted(_all_projects().filter(district=district), key=lambda p: p.risk_score, reverse=True)

    recent_ids = [i for i in request.session.get("recent_projects", []) if isinstance(i, int)]
    by_id = Project.objects.in_bulk(recent_ids)
    recent = [by_id[i] for i in recent_ids if i in by_id]

    raw_last = request.COOKIES.get("last_district", "")
    last_district = raw_last if re.fullmatch(r"[A-Z]{2}\d{2}", raw_last) else None

    response = render(request, "tracker/district_detail.html", {
        "district": district,
        "projects": projects,
        "recent_projects": recent,
        "last_district": last_district,   # read a validated cookie
    })
    response.set_cookie(
        "last_district",
        district.code,
        max_age=60 * 60 * 24 * 7,
        httponly=True,
        samesite="Lax",
        secure=not settings.DEBUG,
    )
    return response


def register(request):
    """Self-registration for new users, always assigned the read-only Viewers role."""
    if request.user.is_authenticated:
        return redirect("dashboard")

    if request.method == "POST":
        form = RegisterForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                user = form.save(commit=False)
                user.is_staff = False
                user.is_superuser = False
                user.is_active = True
                user.save()

                viewers_group, created = Group.objects.get_or_create(name="Viewers")
                if created:
                    view_perm = Permission.objects.filter(
                        content_type__app_label="tracker",
                        codename="view_project",
                    )
                    viewers_group.permissions.set(view_perm)
                user.groups.set([viewers_group])

            authenticated_user = authenticate(
                request,
                username=user.username,
                password=form.cleaned_data["password1"],
            )
            if authenticated_user is not None:
                auth_login(request, authenticated_user)
                messages.success(request, "Account created! You are now logged in with Viewer access.")
                return redirect("dashboard")

            messages.success(request, "Account created successfully. Please log in.")
            return redirect("login")
    else:
        form = RegisterForm()

    return render(request, "registration/register.html", {"form": form})


def custom_404(request, exception):
    return render(request, "404.html", status=404)
