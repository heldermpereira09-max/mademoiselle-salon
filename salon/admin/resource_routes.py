from flask import flash, redirect, render_template, request, url_for
from . import admin
from .auth import get_current_admin, permission_required
from .catalog_routes import _audit
from ..app import db
from ..models.models import Resource, Salon
from ..waiting_list_operations import safe_scan_waiting_list

@admin.route("/resources", methods=["GET","POST"])
@permission_required("resources")
def resources():
    if request.method=="POST":
        salon=db.session.get(Salon,request.form.get("salon_id",type=int)); name=request.form.get("name","").strip()
        if not salon or not name: flash("Nome e salão são obrigatórios.","error")
        else:
            item=Resource(salon=salon,name=name,description=request.form.get("description","").strip() or None,notes=request.form.get("notes","").strip() or None,is_active=True)
            db.session.add(item); db.session.commit(); _audit("create_resource",f"resource:{item.id}",None,{"name":name,"salon_id":salon.id}); flash("Recurso criado.","success")
            return redirect(url_for("admin.resources"))
    return render_template("admin/resources.html",admin_user=get_current_admin(),resources=Resource.query.order_by(Resource.salon_id,Resource.name).all(),salons=Salon.query.order_by(Salon.name).all())

@admin.route("/resources/<int:resource_id>/toggle",methods=["POST"])
@permission_required("resources")
def resource_toggle(resource_id):
    item=Resource.query.filter_by(id=resource_id).first_or_404(); old=item.is_active; item.is_active=not old; db.session.commit(); _audit("toggle_resource",f"resource:{item.id}",old,item.is_active); safe_scan_waiting_list(administrator=get_current_admin(),origin=f"resource_toggled:{item.id}"); return redirect(url_for("admin.resources"))
