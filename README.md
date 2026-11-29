# LandWatch: Predictive Analytics System for Early Detection of Land Acquisition Delays
Ministry of Rural Development topic. Built with Django + SQLite + Bootstrap 5 + Chart.js.

## What it does (one sentence)
Officers enter land acquisition projects and track 7 legal stages; the system compares planned vs. actual
progress and calculates a **Delay Risk Score (0-100)** so that projects likely to get stuck are flagged early.

## Run it
```bash
python -m venv .venv
.venv\Scripts\activate          # Windows   (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
python manage.py migrate
python manage.py load_demo_data
python manage.py runserver
```
Open http://127.0.0.1:8000/ and log in:

| User | Password | Role |
|---|---|---|
| admin | admin12345 | Superuser (also /admin/) |
| officer | demo12345 | Officers group: add/edit projects, complete stages, add remarks |
| viewer | demo12345 | Viewers group: read-only |

Run tests: `python manage.py test`

## How the risk score works (rule-based, fully explainable)
| Factor | Max points |
|---|---|
| Current stage overdue (90+ days = full points) | 30 |
| Share of finished stages that were completed late | 20 |
| Landowners who have not given consent | 20 |
| Compensation still unpaid | 15 |
| Court case / litigation | 15 |

Total 0-100. **Low** under 34, **Medium** 34-66, **High** 67+. The detail page shows exactly how many points
each factor contributed. The logic is in `Project.risk_breakdown()` in `tracker/models.py`.
It is "predictive" in the sense of early warning: it flags projects *before* they become badly delayed.
(Future work: train a machine-learning model once enough real historical data exists.)

## Syllabus map
| Unit | Where |
|---|---|
| I: project, app, manage.py | `mord_system/` (project), `tracker/` (app), commands `startapp`, `makemigrations`, `migrate`, `runserver`, `test`, custom command `load_demo_data` |
| II: views, URLs | `tracker/views.py`, `tracker/urls.py`: `<int:pk>` parameter URLs, **regex URL** `^district/(?P<code>[A-Z]{2}\d{2})/$`, `request.GET`/`POST`, `get_object_or_404`, **custom 404** (`handler404`) |
| III: templates, testing | `base.html` + `{% extends %}`/`{% block %}`, `{% for %}`/`{% if %}`/`{% empty %}`, `{% include %}`, `{% url %}`, filters (`date`, `pluralize`, `default`), `json_script`; `tracker/tests.py` (17 tests) |
| IV: forms | `tracker/forms.py`: ModelForm with `clean()` validation, GET search form, `{% csrf_token %}`, redirect after POST |
| V: models, admin | `tracker/models.py` (4 models, ForeignKeys), migrations, ORM (`filter`, `select_related`, `prefetch_related`), `admin.py` (inline stages), groups/permissions in `load_demo_data`, `DATABASES` = SQLite in settings |
| VI: sessions, cookies, auth | `LoginView`/`LogoutView`, `@login_required`, `@permission_required`; **session** stores recently viewed projects; **cookie** `last_district` (7 days) |

## Demo flow (5-7 min)
1. Problem in one sentence, then log in as **officer**.
2. Dashboard: cards, doughnut chart, bar chart, top-5 risky projects.
3. Open a high-risk project: stage timeline + "Why this risk score?" breakdown.
4. Mark a stage complete (try a future date for the validation error), add a remark.
5. Add a project with consented owners > total owners (validation error), then fix it (redirect after POST).
6. Log out, log in as **viewer**: no Edit/Add buttons, `/projects/add/` gives 403.
7. Visit `/district/PB01/`: regex URL; show the cookie and session in browser DevTools -> Application.
8. Visit a bad URL for the 404 (run with DEBUG=False to show the custom page).
9. Django admin and the shell: `Project.objects.filter(has_litigation=True)`.

## Likely viva questions
- Project vs. app? `makemigrations` vs. `migrate`?
- How does CSRF work and what does `{% csrf_token %}` do?
- Session vs. cookie, and where is each stored? (session data is in the DB; the browser only holds a session id cookie)
- How do the ForeignKeys work (`related_name="stages"`)?
- Why a rule-based score instead of ML? (Explainable, no real historical dataset available, easy to audit)
- How are permissions enforced? (`@permission_required` in views, `perms` in templates, groups set in `load_demo_data`)
- Why `prefetch_related("stages")`? (avoids one query per project when calculating risk)

## Styling and offline use
All styling is in **one file**: `tracker/static/tracker/css/landwatch.css` (colours are variables at the top, in `:root`).
Bootstrap, Bootstrap Icons, Chart.js and the Inter font are bundled in `tracker/static/tracker/vendor/`,
so the site looks identical with **no internet connection**. Templates load them with `{% load static %}` and `{% static '...' %}`.
When `DEBUG = False`, run `python manage.py runserver --insecure` so Django still serves the static files.
