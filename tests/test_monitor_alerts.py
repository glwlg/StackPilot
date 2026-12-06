from app.services.monitor_service import build_alerts


def test_stopped_containers_do_not_create_alerts_even_with_old_health_status():
    containers = [
        {"name": "stopped", "status": "exited", "health": None},
        {"name": "previously-unhealthy", "status": "exited", "health": "unhealthy"},
        {"name": "paused", "status": "paused", "health": "unhealthy"},
        {"name": "created", "status": "created", "health": None},
    ]

    assert build_alerts(containers) == []


def test_running_container_with_failed_health_check_still_creates_alert():
    containers = [
        {"name": "healthy", "status": "running", "health": "healthy"},
        {"name": "unhealthy", "status": "running", "health": "unhealthy"},
        {"name": "stopped", "status": "exited", "health": None},
    ]

    assert build_alerts(containers) == [
        {"level": "critical", "title": "unhealthy 健康检查失败", "message": "容器报告 unhealthy"}
    ]
