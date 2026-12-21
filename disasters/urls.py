from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

app_name = 'disasters'

router = DefaultRouter()
router.register(r'events', views.DisasterEventViewSet, basename='disaster-event')

urlpatterns = [
    path('sachet/', views.sachet_alerts, name='sachet-alerts'),
    path('devices/location/', views.update_device_location, name='device-location-update'),
    path(
        'devices/<int:device_id>/location/',
        views.update_device_location,
        name='device-location-update-by-id',
    ),
    path('', include(router.urls)),
]
