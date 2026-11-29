from django.contrib import admin

from .models import District, Project, Remark, Stage


class StageInline(admin.TabularInline):
    model = Stage
    extra = 0


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ("title", "district", "project_type", "risk_score", "risk_level", "has_litigation")
    list_filter = ("district", "project_type", "has_litigation")
    search_fields = ("title",)
    inlines = [StageInline]


@admin.register(District)
class DistrictAdmin(admin.ModelAdmin):
    list_display = ("name", "state", "code")


admin.site.register(Remark)
