from datetime import date, timedelta

from salon.app import db
from salon.models.models import Salon, Service, ServiceCategory, WaitingListEntry
from salon.waiting_list_operations import scan_waiting_list


def test_expiry_is_committed_and_notification_is_idempotent(app, monkeypatch):
    with app.app_context():
        salon=Salon(name="Expiry",slug="expiry")
        category=ServiceCategory(salon=salon,name_pt="Teste",name_en="Test")
        service=Service(category=category,name_pt="Teste",name_en="Test",price=10,duration_minutes=30)
        db.session.add_all([salon,category,service]);db.session.flush()
        from salon.customer_service import resolve_customer
        customer=resolve_customer(name="Maria",phone="912345699",email="maria@example.com",language="pt")
        entry=WaitingListEntry(customer=customer,client_name="Maria",client_phone="+351912345699",
            client_email="maria@example.com",language="pt",contact_consent=True,contact_channel="both",
            salon=salon,service=service,category=category,status="waiting",valid_until=date.today()-timedelta(days=1))
        db.session.add(entry);db.session.commit()
        calls=[]
        monkeypatch.setattr("salon.waiting_list_expiry.send_waiting_list_expired_whatsapp",lambda entry: (_ for _ in ()).throw(RuntimeError("provider down")))
        monkeypatch.setattr("salon.waiting_list_expiry.send_waiting_list_expired_email",lambda **kwargs: (_ for _ in ()).throw(RuntimeError("provider down")))
        scan_waiting_list(days=0)
        db.session.refresh(entry)
        assert entry.status=="expired" and entry.expiry_notification_status=="failed"
        assert entry.expiry_notification_attempted_at is not None
        first=len(entry.history)
        scan_waiting_list(days=0);db.session.refresh(entry)
        assert len(entry.history)==first
