from datetime import datetime, timedelta
from .models.models import Booking, BookingResource, Resource, ServiceResource, StaffBlock, StaffResourceAssignment, StaffSalonAssignment, StaffSchedulePeriod, StaffServiceAssignment


def salon_block_conflict(salon, start, end):
    """Single source of truth for active salon-wide block overlap."""
    blocks = StaffBlock.query.filter(
        StaffBlock.salon_id == salon.id,
        StaffBlock.staff_member_id.is_(None),
        StaffBlock.is_active.is_(True),
    ).all()
    for block in blocks:
        if block.block_type == "salon_full_day":
            first = block.starts_at.date()
            last_exclusive = block.ends_at.date()
            if block.ends_at.time() != datetime.min.time():
                last_exclusive += timedelta(days=1)
            if start.date() < last_exclusive and end.date() >= first:
                return block
        elif block.starts_at < end and block.ends_at > start:
            return block
    return None


def staff_service_duration(staff, service):
    assignment = StaffServiceAssignment.query.filter_by(staff_member_id=staff.id, service_id=service.id, is_active=True).first()
    return assignment.duration_minutes if assignment and assignment.duration_minutes else service.duration_minutes


def authorized_resource_ids(staff, salon):
    assignments=StaffResourceAssignment.query.filter_by(staff_member_id=staff.id,is_active=True).all()
    if assignments: return {item.resource_id for item in assignments if item.resource.salon_id==salon.id and item.resource.is_active}
    return {item.id for item in Resource.query.filter_by(salon_id=salon.id,is_active=True).all()}


def select_resources(staff, salon, service, start, duration, explicit_ids=None, exclude_booking_id=None, ignore_salon_blocks=False):
    if not ignore_salon_blocks and salon_block_conflict(salon, start, start + timedelta(minutes=duration)):
        return [],"O salão possui um bloqueio neste período."
    required=[item.resource for item in ServiceResource.query.filter_by(service_id=service.id).all()]
    allowed=authorized_resource_ids(staff,salon); explicit=set(explicit_ids or []); selected=[]; end=start+timedelta(minutes=duration)
    for resource in sorted(required,key=lambda r:(0 if r.id in explicit else 1,r.display_order,r.id)):
        if resource.salon_id!=salon.id or not resource.is_active or resource.id not in allowed: return [],"Recurso necessário não autorizado ou indisponível."
        query=Booking.query.join(BookingResource).filter(BookingResource.resource_id==resource.id,Booking.appointment_date==start.date(),Booking.status.notin_(("cancelled","rejected")))
        if exclude_booking_id: query=query.filter(Booking.id!=exclude_booking_id)
        if any(start < b.appointment_datetime+timedelta(minutes=b.service_duration_minutes) and end>b.appointment_datetime for b in query): return [],"Um recurso necessário já está ocupado."
        selected.append(resource)
    return selected,None


def validate_staff_assignment(staff, salon, service, start, exclude_booking_id=None, explicit_resource_ids=None, ignore_salon_blocks=False):
    errors=[]
    authorized = StaffServiceAssignment.query.filter_by(staff_member_id=staff.id, service_id=service.id, is_active=True).first()
    at_salon = StaffSalonAssignment.query.filter_by(staff_member_id=staff.id, salon_id=salon.id, is_active=True).first()
    if not staff.is_active or not authorized or not at_salon: return ["Funcionária não autorizada para este serviço e salão."]
    duration=staff_service_duration(staff,service); end=start+timedelta(minutes=duration); buffered_end=end+timedelta(minutes=staff.booking_buffer_minutes or 0)
    periods=StaffSchedulePeriod.query.filter_by(staff_member_id=staff.id,weekday=start.weekday(),is_active=True).all()
    if periods and not any(start.time()>=p.start_time and end.time()<=p.end_time and not(p.break_start and p.break_end and start.time()<p.break_end and end.time()>p.break_start) for p in periods): errors.append("Fora do horário da funcionária.")
    if StaffBlock.query.filter(StaffBlock.staff_member_id==staff.id,StaffBlock.is_active.is_(True),StaffBlock.starts_at<buffered_end,StaffBlock.ends_at>start).first(): errors.append("A funcionária possui um bloqueio neste período.")
    if not ignore_salon_blocks and salon_block_conflict(salon,start,buffered_end): errors.append("O salão possui um bloqueio neste período.")
    query=Booking.query.filter(Booking.staff_member_id==staff.id,Booking.appointment_date==start.date(),Booking.status.notin_(("cancelled","rejected")))
    if exclude_booking_id: query=query.filter(Booking.id!=exclude_booking_id)
    for booking in query:
        other_start=booking.appointment_datetime; other_end=other_start+timedelta(minutes=booking.service_duration_minutes+(staff.booking_buffer_minutes or 0))
        if start<other_end and buffered_end>other_start: errors.append("A funcionária já está ocupada neste período."); break
    _,resource_error=select_resources(staff,salon,service,start,duration,explicit_resource_ids,exclude_booking_id,ignore_salon_blocks)
    if resource_error: errors.append(resource_error)
    return errors


def choose_staff(salon, service, start):
    candidates=[]
    assignments=StaffServiceAssignment.query.filter_by(service_id=service.id,is_active=True).all()
    for assignment in assignments:
        staff=assignment.staff_member
        if not validate_staff_assignment(staff,salon,service,start):
            load=Booking.query.filter_by(staff_member_id=staff.id,appointment_date=start.date()).count()
            candidates.append((load,staff.display_order,staff.id,staff))
    return min(candidates,key=lambda item:item[:3])[3] if candidates else None
