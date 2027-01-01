from django.contrib import admin

from .models import BigCost, GoalEntry, Samity, SamityEntry, SamityMember, SavingsGoal


class GoalEntryInline(admin.TabularInline):
    model = GoalEntry
    extra = 0


@admin.register(SavingsGoal)
class SavingsGoalAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "target_amount", "target_date", "is_active", "reached_at")
    list_filter = ("is_active",)
    inlines = [GoalEntryInline]


class SamityEntryInline(admin.TabularInline):
    model = SamityEntry
    extra = 0


class SamityMemberInline(admin.TabularInline):
    model = SamityMember
    extra = 0


@admin.register(Samity)
class SamityAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "kind", "amount", "shares", "members", "is_active")
    list_filter = ("kind", "is_active")
    inlines = [SamityMemberInline, SamityEntryInline]


@admin.register(BigCost)
class BigCostAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "amount", "date", "every", "is_active")
    list_filter = ("every", "is_active")
