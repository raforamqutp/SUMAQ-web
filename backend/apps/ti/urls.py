from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    TicketViewSet,
    KdbArticleViewSet,
    MonitoringEventViewSet,
    MonitoringPolicyViewSet,
    JiraConfigStatusView,
    JiraTestConnectionView,
    ContinuityViewSet,
    CriticalServiceConfigViewSet,
    DrpProtocolStepViewSet,
)

router = DefaultRouter()
router.register(r'tickets', TicketViewSet, basename='ti-tickets')
router.register(r'kdb', KdbArticleViewSet, basename='ti-kdb')
router.register(r'monitoring/policies', MonitoringPolicyViewSet, basename='ti-monitoring-policies')
router.register(r'monitoring', MonitoringEventViewSet, basename='ti-monitoring')
router.register(r'continuity/services', CriticalServiceConfigViewSet, basename='ti-continuity-services')
router.register(r'continuity/protocols', DrpProtocolStepViewSet, basename='ti-continuity-protocols')
router.register(r'continuity', ContinuityViewSet, basename='ti-continuity')

urlpatterns = [
    path('jira/config/', JiraConfigStatusView.as_view(), name='ti-jira-config'),
    path('jira/test-connection/', JiraTestConnectionView.as_view(), name='ti-jira-test-connection'),
    path('', include(router.urls)),
]
