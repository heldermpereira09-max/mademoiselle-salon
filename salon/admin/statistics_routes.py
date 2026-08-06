import csv
import io

from flask import Response, abort, render_template, request

from . import admin
from .auth import get_current_admin, permission_required
from .security import audit_event
from ..app import db
from ..models.models import Salon, Service, ServiceCategory, StaffMember
from ..statistics_service import build_statistics, format_eur


def _safe_csv(value):
    text = str(value if value is not None else "")
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) else text


@admin.route("/statistics")
@permission_required("statistics_view")
def statistics():
    administrator = get_current_admin()
    report = build_statistics(request.args, administrator)
    permitted = report["salon_ids"] if not administrator.is_superadmin else None
    salons_query = Salon.query
    if permitted is not None: salons_query = salons_query.filter(Salon.id.in_(permitted))
    return render_template(
        "admin/statistics.html", admin_user=administrator, report=report,
        show_financial=administrator.can("statistics_financial"),
        show_customers=administrator.can("statistics_customers"),
        show_staff=administrator.can("statistics_staff"),
        salons=salons_query.order_by(Salon.name).all(),
        staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.name).all(),
        services=Service.query.order_by(Service.name_pt).all(),
        categories=ServiceCategory.query.order_by(ServiceCategory.name_pt).all(),
        format_eur=format_eur,
    )


@admin.route("/statistics/export.csv")
@permission_required("statistics_export")
def statistics_export():
    administrator = get_current_admin()
    report = build_statistics(request.args, administrator)
    export_type = request.args.get("export", "summary")
    if export_type not in {"summary", "bookings", "services", "salons", "staff", "waiting_list"}:
        abort(400)
    if export_type in {"summary", "bookings", "services", "salons", "staff"} and not administrator.can("statistics_financial"):
        include_financial = False
    else:
        include_financial = administrator.can("statistics_financial")
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    if export_type == "summary":
        writer.writerow(["Indicador", "Valor"])
        for key, label in (("total", "Marcações"), ("completed", "Concluídas"), ("future", "Futuras"), ("cancelled", "Canceladas")):
            writer.writerow([label, report["metrics"][key]])
        if include_financial:
            writer.writerow(["Valor dos serviços concluídos", report["metrics"]["realized"]])
            writer.writerow(["Valor previsto", report["metrics"]["predicted"]])
    elif export_type == "bookings":
        headers = ["Data", "Hora", "Salão", "Serviço", "Estado", "Duração (min)"]
        if include_financial: headers.append("Preço histórico")
        writer.writerow(headers)
        for booking in report["bookings"]:
            row = [booking.appointment_date, booking.appointment_time.strftime("%H:%M"), booking.salon.name, booking.service.name_pt, booking.status, booking.service_duration_minutes]
            if include_financial: row.append(booking.service_price)
            writer.writerow([_safe_csv(value) for value in row])
    elif export_type == "services":
        writer.writerow(["Serviço", "Salão", "Marcações", "Concluídas", "Canceladas"] + (["Valor concluído"] if include_financial else []))
        for row in report["services"]:
            values = [row["name"], row["salon"], row["bookings"], row["completed"], row["cancelled"]]
            if include_financial: values.append(row["value"])
            writer.writerow([_safe_csv(value) for value in values])
    elif export_type == "salons":
        writer.writerow(["Salão", "Marcações", "Cancelamentos"] + (["Valor concluído", "Valor previsto"] if include_financial else []))
        for _, row in report["salons"]:
            values = [row["name"], row["bookings"], row["cancelled"]]
            if include_financial: values.extend([row["completed_value"], row["predicted"]])
            writer.writerow([_safe_csv(value) for value in values])
    elif export_type == "staff":
        writer.writerow(["Funcionária", "Concluídas", "Futuras", "Cancelamentos", "Minutos ocupados"] + (["Valor concluído"] if include_financial else []))
        for _, row in report["staff"]:
            values = [row["name"], row["completed"], row["future"], row["cancelled"], row["minutes"]]
            if include_financial: values.append(row["value"])
            writer.writerow([_safe_csv(value) for value in values])
    else:
        writer.writerow(["Indicador", "Valor"])
        for key, label in (("entries", "Entradas"), ("active", "Ativas"), ("offers", "Ofertas"), ("accepted", "Aceites"), ("expired", "Expiradas"), ("cancelled", "Canceladas")):
            writer.writerow([label, report["waitlist"][key]])
    audit_event("statistics_export", "success", administrator, "statistics", export_type, new={"start": report["start"], "end": report["end"], "salon_ids": report["salon_ids"]})
    db.session.commit()
    return Response("\ufeff" + output.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="statistics-{export_type}.csv"'})
