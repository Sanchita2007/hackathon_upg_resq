from dataclasses import dataclass
import logging
from django.utils.module_loading import import_string

from . import conf
from .models import DisasterDelivery

logger = logging.getLogger(__name__)


@dataclass
class SendResult:
    accepted: bool
    provider_message_id: str = ''
    error: str = ''


class BaseAlertSender:
    """Replaceable alert dispatch backend."""

    def send(self, delivery: DisasterDelivery) -> SendResult:
        raise NotImplementedError


class LoggingAlertSender(BaseAlertSender):
    """
    Default hackathon sender: logs dispatch metadata without calling external providers
    and without logging push tokens or user locations.
    """

    def send(self, delivery: DisasterDelivery) -> SendResult:
        event = delivery.event
        logger.info(
            'DISASTER_ALERT_DISPATCH event=%s type=%s delivery=%s device=%s hop=%s attempt=%s',
            event.id,
            event.disaster_type,
            delivery.id,
            delivery.device_id,
            delivery.hop_number,
            delivery.attempts,
        )
        return SendResult(
            accepted=True,
            provider_message_id=f'log-{delivery.id}-{delivery.attempts}',
        )


def get_alert_sender() -> BaseAlertSender:
    sender_path = conf.get_alert_sender_path()
    if callable(sender_path) and not isinstance(sender_path, str):
        obj = sender_path() if isinstance(sender_path, type) else sender_path
        return obj
    cls_or_obj = import_string(sender_path)
    return cls_or_obj() if isinstance(cls_or_obj, type) else cls_or_obj
