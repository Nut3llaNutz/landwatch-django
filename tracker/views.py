from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import ProjectForm, RemarkForm, StageCompleteForm
from .models import District, Project, Stage, create_default_stages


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
    district_id = request.GET.get("district", "")
    level = request.GET.get("level", "")
    if q:
        projects = projects.filter(title__icontains=q)
    if district_id:
        projects = projects.filter(district_id=district_id)

    projects = list(projects)
    if level:  # risk level is calculated in Python, so filter it here
        projects = [p for p in projects if p.risk_level == level]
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
        form.save()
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
    return redirect("project_detail", pk=pk)


@login_required
@permission_required("tracker.change_stage", raise_exception=True)
@require_POST
def stage_complete(request, stage_id):
    stage = get_object_or_404(Stage, pk=stage_id)
    form = StageCompleteForm(request.POST)
    if form.is_valid():
        stage.actual_date = form.cleaned_data["actual_date"]
        stage.save()
        messages.success(request, f"'{stage.name}' marked complete.")
    else:
        messages.error(request, "; ".join(form.errors["actual_date"]))
    return redirect("project_detail", pk=stage.project_id)


@login_required
def district_detail(request, code):
    """Reached through a regex URL such as /district/PB01/ ."""
    district = get_object_or_404(District, code=code)
    projects = sorted(_all_projects().filter(district=district), key=lambda p: p.risk_score, reverse=True)

    recent_ids = request.session.get("recent_projects", [])
    recent = [p for p in (Project.objects.filter(pk=i).first() for i in recent_ids) if p]

    response = render(request, "tracker/district_detail.html", {
        "district": district,
        "projects": projects,
        "recent_projects": recent,
        "last_district": request.COOKIES.get("last_district"),   # read a cookie
    })
    response.set_cookie("last_district", district.code, max_age=60 * 60 * 24 * 7)  # write a cookie (7 days)
    return response


def custom_404(request, exception):
    return render(request, "404.html", status=404)
