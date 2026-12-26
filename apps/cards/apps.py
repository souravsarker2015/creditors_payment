from django.apps import AppConfig


class CardsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.cards"
    verbose_name = "Credit cards"

    def ready(self):
        from django.db.models.signals import post_delete, post_save

        from apps.trash.services import GUARDS

        from .guard import restoring
        from .models import CardEntry

        if restoring not in GUARDS:                       # Undo never takes a card over its limit
            GUARDS.append(restoring)

        from . import ready

        ready.connect()                                   # …and the pay plan is made again before it's opened

        def changed(sender, instance, **kwargs):          # a record changed: dollar moves to remind about may have too
            from .models import Card
            from .usdfix import forget

            user_id = Card.objects.filter(pk=instance.card_id).values_list("user_id", flat=True).first()
            if user_id:
                forget(user_id)

        post_save.connect(changed, sender=CardEntry, dispatch_uid="cards-usdfix-save")
        post_delete.connect(changed, sender=CardEntry, dispatch_uid="cards-usdfix-delete")
