from django.conf import settings


def get_max_hops() -> int:
    return int(getattr(settings, 'DISASTER_MAX_HOPS', 10))


def get_max_recipients() -> int:
    return int(getattr(settings, 'DISASTER_MAX_RECIPIENTS', 500))


def get_max_origin_distance_km() -> float:
    return float(getattr(settings, 'DISASTER_MAX_ORIGIN_DISTANCE_KM', 5.0))


def get_hop_radius_m() -> float:
    return float(getattr(settings, 'DISASTER_HOP_RADIUS_M', 500.0))


def get_location_max_age_minutes() -> int:
    return int(getattr(settings, 'DISASTER_LOCATION_MAX_AGE_MINUTES', 10))


def get_location_max_accuracy_m() -> float:
    return float(getattr(settings, 'DISASTER_LOCATION_MAX_ACCURACY_M', 100.0))


def get_report_expiry_minutes() -> int:
    return int(getattr(settings, 'DISASTER_REPORT_EXPIRY_MINUTES', 60))


def get_report_rate_limit_count() -> int:
    return int(getattr(settings, 'DISASTER_REPORT_RATE_LIMIT_COUNT', 5))


def get_report_rate_limit_window_seconds() -> int:
    return int(getattr(settings, 'DISASTER_REPORT_RATE_LIMIT_WINDOW_SECONDS', 300))


def get_dispatch_max_retries() -> int:
    return int(getattr(settings, 'DISASTER_DISPATCH_MAX_RETRIES', 3))


def get_dispatch_backoff_base_seconds() -> int:
    return int(getattr(settings, 'DISASTER_DISPATCH_BACKOFF_BASE_SECONDS', 30))


def get_stuck_sending_timeout_seconds() -> int:
    return int(getattr(settings, 'DISASTER_STUCK_SENDING_TIMEOUT_SECONDS', 300))


def get_alert_sender_path() -> str:
    return getattr(
        settings,
        'DISASTER_ALERT_SENDER',
        'disasters.sender.LoggingAlertSender',
    )
