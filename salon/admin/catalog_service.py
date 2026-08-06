from ..app import db
from ..models.models import Service, ServiceCategory


def copy_services(source_salon, destination_salon):
    copied = []
    existing_categories = {
        (category.name_pt.strip().lower(), category.name_en.strip().lower()): category
        for category in destination_salon.categories
    }
    for source_category in source_salon.categories:
        category_key = (
            source_category.name_pt.strip().lower(),
            source_category.name_en.strip().lower(),
        )
        destination_category = existing_categories.get(category_key)
        if destination_category is None:
            destination_category = ServiceCategory(
                salon=destination_salon,
                name_pt=source_category.name_pt,
                name_en=source_category.name_en,
                icon=source_category.icon,
                display_order=source_category.display_order,
                is_active=source_category.is_active,
            )
            db.session.add(destination_category)
            existing_categories[category_key] = destination_category
        existing_services = {
            (service.name_pt.strip().lower(), service.name_en.strip().lower())
            for service in destination_category.services
        }
        for source_service in source_category.services:
            service_key = (
                source_service.name_pt.strip().lower(),
                source_service.name_en.strip().lower(),
            )
            if service_key in existing_services:
                continue
            db.session.add(
                Service(
                    category=destination_category,
                    name_pt=source_service.name_pt,
                    name_en=source_service.name_en,
                    description_pt=source_service.description_pt,
                    description_en=source_service.description_en,
                    duration_minutes=source_service.duration_minutes,
                    price=source_service.price,
                    active=source_service.active,
                    display_order=source_service.display_order,
                )
            )
            existing_services.add(service_key)
            copied.append(source_service.name_pt)
    return copied
