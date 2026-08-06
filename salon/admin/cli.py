import click
from flask.cli import with_appcontext

from ..app import db
from ..models.models import AdminUser, Customer
from ..customer_service import normalize_phone, normalize_search_text


@click.command("create-admin")
@click.option("--name", prompt="Nome", help="Nome do administrador.")
@click.option("--email", prompt="Email", help="Email único do administrador.")
@click.option(
    "--password",
    prompt="Palavra-passe",
    hide_input=True,
    confirmation_prompt=True,
    help="Palavra-passe do administrador.",
)
@with_appcontext
def create_admin_command(name, email, password):
    """Cria um utilizador administrador."""
    name = name.strip()
    email = email.strip().lower()

    if not name or not email or not password:
        raise click.ClickException("Nome, email e palavra-passe são obrigatórios.")

    if "@" not in email:
        raise click.ClickException("Introduza um endereço de email válido.")

    if len(password) < 12:
        raise click.ClickException(
            "A palavra-passe deve ter pelo menos 12 caracteres."
        )

    if AdminUser.query.filter_by(email=email).first() is not None:
        raise click.ClickException("Já existe um administrador com este email.")

    admin_user = AdminUser(name=name, email=email, is_active=True, role="superadmin")
    admin_user.set_password(password)
    db.session.add(admin_user)
    db.session.commit()

    click.echo(f"Administrador criado: {admin_user.email}")


@click.command("customers-rebuild-search-index")
@with_appcontext
def rebuild_customer_search_command():
    """Reconstrói de forma idempotente os campos usados na pesquisa de clientes."""
    changed=0
    for customer in Customer.query.order_by(Customer.id).all():
        search_name=normalize_search_text(customer.name)
        normalized_phone=normalize_phone(customer.phone)
        if customer.search_name!=search_name or (normalized_phone and customer.phone_normalized!=normalized_phone):
            customer.search_name=search_name
            if normalized_phone: customer.phone_normalized=normalized_phone
            changed+=1
    db.session.commit()
    click.echo(f"Índice de pesquisa reconstruído: {changed} cliente(s) atualizado(s).")
