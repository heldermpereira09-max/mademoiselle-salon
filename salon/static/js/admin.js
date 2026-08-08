document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-phone-country-search]").forEach((search) => {
    const select = document.getElementById(search.dataset.countrySelect);
    const results = document.getElementById(search.getAttribute("aria-controls"));
    const empty = search.parentElement.querySelector("[data-phone-country-empty]");
    if (!select || !results) return;
    const options = Array.from(select.options);
    const normalized = (value) => value.toLocaleLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    const close = () => { results.hidden = true; search.setAttribute("aria-expanded", "false"); };
    const choose = (option) => { select.value = option.value; select.dispatchEvent(new Event("change", {bubbles: true})); search.value = option.textContent.trim(); close(); search.focus(); };
    const render = () => {
      const query = search.value.trim().toLocaleLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
      const matches = options.filter((option) => !query || normalized(`${option.textContent} ${option.value}`).includes(query)).slice(0, query ? 20 : 7);
      results.replaceChildren();
      matches.forEach((option) => {
        const button = document.createElement("button"); button.type = "button"; button.role = "option";
        button.className = "admin-phone-country-result"; button.textContent = option.textContent.trim();
        button.setAttribute("aria-selected", String(option.value === select.value));
        button.addEventListener("click", () => choose(option)); results.appendChild(button);
      });
      empty.hidden = matches.length > 0; results.hidden = matches.length === 0;
      search.setAttribute("aria-expanded", String(matches.length > 0));
    };
    search.addEventListener("focus", render); search.addEventListener("input", render);
    search.addEventListener("search", (event) => { event.preventDefault(); render(); });
    search.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); results.querySelector('[role="option"]')?.click(); }
      else if (event.key === "Escape") { event.preventDefault(); search.value = ""; empty.hidden = true; close(); }
      else if (event.key === "ArrowDown") { event.preventDefault(); results.querySelector('[role="option"]')?.focus(); }
    });
  });
  const csrfToken = document.querySelector('meta[name="admin-csrf-token"]')?.content;
  document.querySelectorAll('form[method="post"], form[method="POST"]').forEach((form) => {
    if (csrfToken && !form.querySelector('input[name="csrf_token"]')) {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = "csrf_token";
      input.value = csrfToken;
      form.prepend(input);
    }
    form.addEventListener("submit", (event) => {
      if (document.activeElement?.matches("[data-phone-country-search]")) { event.preventDefault(); return; }
      const message = form.dataset.confirmSubmit;
      if (message && !window.confirm(message)) { event.preventDefault(); return; }
      if (form.matches(".admin-booking-form")) {
        if (form.dataset.submitting === "true") { event.preventDefault(); return; }
        form.dataset.submitting = "true";
        form.querySelectorAll('button[type="submit"], input[type="submit"]').forEach((button) => {
          button.disabled = true; button.setAttribute("aria-busy", "true");
          if (button.tagName === "BUTTON") button.textContent = "A guardar…";
        });
      }
    });
  });

  document.querySelectorAll("[data-dirty-form]").forEach((form) => {
    let dirty = false;
    let submitting = false;
    form.addEventListener("input", () => { dirty = true; });
    form.addEventListener("change", () => { dirty = true; });
    form.addEventListener("submit", () => { submitting = true; });
    window.addEventListener("beforeunload", (event) => {
      if (!dirty || submitting) return;
      event.preventDefault();
      event.returnValue = "Existem alterações não guardadas.";
    });
    document.querySelectorAll("a[href]").forEach((link) => link.addEventListener("click", (event) => {
      if (!dirty || submitting) return;
      if (!window.confirm("Existem alterações não guardadas. Descartar alterações?")) event.preventDefault();
    }));
  });

  const backdrop = document.querySelector("[data-sheet-backdrop]");
  const sheets = Array.from(document.querySelectorAll(".admin-bottom-sheet"));
  const closeSheets = () => { sheets.forEach((sheet) => { sheet.hidden = true; }); if (backdrop) backdrop.hidden = true; document.body.classList.remove("has-admin-sheet"); };
  const openSheet = (sheet) => { closeSheets(); if (!sheet) return; sheet.hidden = false; if (backdrop) backdrop.hidden = false; document.body.classList.add("has-admin-sheet"); sheet.querySelector("a,button")?.focus(); };
  document.querySelectorAll("[data-close-sheet]").forEach((button) => button.addEventListener("click", closeSheets));
  backdrop?.addEventListener("click", closeSheets);
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeSheets(); });
  const quickSheet = document.querySelector("[data-quick-sheet]");
  document.querySelector("[data-open-quick-sheet]")?.addEventListener("click", () => openSheet(quickSheet));
  document.querySelectorAll("[data-waitlist-indicator]").forEach((button) => button.addEventListener("click", () => {
    openSheet(document.getElementById(button.dataset.target));
  }));
  document.querySelectorAll("[data-calendar-empty]").forEach((slot) => slot.addEventListener("click", (event) => {
    event.preventDefault();
    const [hour,minute] = slot.dataset.time.split(":").map(Number); const endMinutes=hour*60+minute+15; const end=`${String(Math.floor(endMinutes/60)).padStart(2,"0")}:${String(endMinutes%60).padStart(2,"0")}`;
    quickSheet.querySelector("[data-new-booking]").href=`${slot.href}`;
    const blockParams={date:slot.dataset.date};
    if(slot.dataset.time){blockParams.start_time=slot.dataset.time;blockParams.end_time=end;}
    if(slot.dataset.salonId)blockParams.salon_id=slot.dataset.salonId;
    quickSheet.querySelector("[data-new-block]").href=`${quickSheet.querySelector("[data-new-block]").pathname}?${new URLSearchParams(blockParams)}`;
    openSheet(quickSheet);
  }));
  const bookingSheet=document.querySelector("[data-booking-sheet]");
  document.querySelectorAll("[data-calendar-booking],.admin-calendar-booking").forEach((booking) => booking.addEventListener("click",(event)=>{event.preventDefault(); const detail=booking.dataset.detailUrl||booking.href; const id=booking.dataset.bookingId||detail.match(/\/bookings\/(\d+)/)?.[1]; const edit=booking.dataset.editUrl||(id?`/admin/bookings/${id}/edit`:detail); bookingSheet.querySelector("[data-booking-detail]").href=detail; bookingSheet.querySelector("[data-booking-edit]").href=edit; bookingSheet.querySelector("[data-booking-reschedule]").href=edit; bookingSheet.querySelector("[data-booking-staff]").href=edit; bookingSheet.querySelector("[data-booking-summary]").textContent=booking.dataset.summary||booking.textContent.trim(); const cancelForm=bookingSheet.querySelector("[data-booking-cancel-form]"); cancelForm.action=booking.dataset.cancelUrl||`/admin/bookings/${id}/cancel`; openSheet(bookingSheet);}));
  const blockSheet=document.querySelector("[data-block-sheet]"); document.querySelectorAll("[data-calendar-block]").forEach((block)=>{block.addEventListener("click",(event)=>{event.preventDefault();event.stopPropagation();blockSheet.querySelector("[data-block-summary]").textContent=block.dataset.summary||block.textContent.trim();blockSheet.querySelector("[data-block-edit]").href=block.dataset.editUrl||block.href;blockSheet.querySelector("[data-block-duplicate]").href=block.dataset.newUrl;blockSheet.querySelector("[data-block-repeat]").href=block.dataset.newUrl;blockSheet.querySelector("[data-block-sync-form]").action=block.dataset.syncUrl;blockSheet.querySelector("[data-block-delete-form]").action=block.dataset.deleteUrl;const groupForm=blockSheet.querySelector("[data-block-delete-group-form]");groupForm.action=block.dataset.deleteUrl;groupForm.hidden=block.dataset.hasGroup!=="true";openSheet(blockSheet);});});
  document.querySelectorAll("[data-calendar-date-action]").forEach((cell) => cell.addEventListener("click", (event) => {
    if (event.target.closest("a,button")) return;
    const trigger = cell.querySelector("[data-calendar-empty]");
    trigger?.click();
  }));
  const salonChecks=document.querySelector("[data-salon-checks]");
  salonChecks?.querySelector("[data-select-all-salons]")?.addEventListener("change",(event)=>{
    salonChecks.querySelectorAll('input[name="salon_ids"]').forEach((input)=>{input.checked=event.target.checked;});
  });
  salonChecks?.querySelector("[data-clear-salons]")?.addEventListener("click",()=>{salonChecks.querySelectorAll('input[name="salon_ids"],input[data-select-all-salons]').forEach((input)=>{input.checked=false;});});
  const refreshBlockDuration=()=>{const full=document.querySelector('input[name="duration_type"]:checked')?.value==="full_day";document.querySelectorAll("[data-block-time]").forEach((field)=>{field.hidden=full;field.querySelector("input").required=!full;});};
  document.querySelectorAll('input[name="duration_type"]').forEach((input)=>input.addEventListener("change",refreshBlockDuration));refreshBlockDuration();

  const salonSelect = document.getElementById("salon_id");
  const serviceSelect = document.getElementById("service_id");

  const filterServices = () => {
    if (!salonSelect || !serviceSelect) return;
    const salonId = salonSelect.value;
    Array.from(serviceSelect.options).forEach((option) => {
      if (!option.value) return;
      option.hidden = Boolean(salonId) && option.dataset.salonId !== salonId;
      option.disabled = option.hidden;
    });
    const selected = serviceSelect.selectedOptions[0];
    if (selected && selected.hidden) serviceSelect.value = "";
  };

  salonSelect?.addEventListener("change", filterServices);
  filterServices();

  const categorySelect = document.querySelector("select[name=category_id]");
  const updateCatalogChoices = () => {
    if (!salonSelect) return;
    const salonId = salonSelect.value;
    categorySelect?.querySelectorAll("option[data-salon-id]").forEach((option) => {
      option.hidden = option.dataset.salonId !== salonId;
      option.disabled = option.hidden;
    });
    if (categorySelect?.selectedOptions[0]?.hidden) categorySelect.value = "";
    document.querySelectorAll("[data-service-staff]").forEach((label) => {
      const allowed = label.dataset.eligibleSalons.split(",").includes(salonId);
      label.hidden = !allowed;
      if (!allowed) label.querySelector("input").checked = false;
    });
  };
  salonSelect?.addEventListener("change", updateCatalogChoices);
  updateCatalogChoices();

  const updateCurrentTimeLines = () => {
    document.querySelectorAll("[data-current-time-line]").forEach((line) => {
      const timeline = line.closest(".admin-day-timeline");
      if (!timeline || timeline.dataset.currentDay !== "true") return;
      const parts = new Intl.DateTimeFormat("en-GB", {
        timeZone: "Europe/Lisbon",
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
      }).formatToParts(new Date());
      const hour = Number(parts.find((part) => part.type === "hour")?.value);
      const minute = Number(parts.find((part) => part.type === "minute")?.value);
      const offset = hour * 60 + minute - 9 * 60;
      line.style.setProperty("--current-minute", String(offset));
      line.hidden = offset < 0 || offset > 600;
    });
  };
  updateCurrentTimeLines();
  if (document.querySelector("[data-current-time-line]")) {
    window.setInterval(updateCurrentTimeLines, 60000);
  }

  const priorityTarget =
    document.querySelector("[data-validation-priority]") ||
    document.querySelector(".admin-field-error") ||
    document.querySelector(".admin-alert-error");
  if (priorityTarget) {
    if (!priorityTarget.hasAttribute("tabindex")) {
      priorityTarget.setAttribute("tabindex", "-1");
    }
    priorityTarget.focus({ preventScroll: true });
    priorityTarget.scrollIntoView({
      block: "center",
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "auto"
        : "smooth",
    });
  }

  document.querySelectorAll("[data-schedule-cell]").forEach((cell) => {
    const active = cell.querySelector("[data-schedule-active]");
    const periods = cell.querySelector("[data-schedule-periods]");
    const addButton = cell.querySelector("[data-add-period]");
    const refresh = () => {
      const enabled = active.checked;
      periods.hidden = !enabled;
      addButton.hidden = !enabled;
      active.nextElementSibling.textContent = enabled ? "Ativo" : "Fechado";
    };
    const addPeriod = () => {
      const key = addButton.dataset.key;
      const row = document.createElement("div");
      row.className = "admin-schedule-period";
      row.innerHTML = `<label><span class="sr-only">Início</span><input name="start__${key}" type="time" step="900" aria-label="Início"></label><span aria-hidden="true">–</span><label><span class="sr-only">Fim</span><input name="end__${key}" type="time" step="900" aria-label="Fim"></label><button type="button" class="admin-period-remove admin-touch" data-remove-period aria-label="Remover período">×</button>`;
      periods.append(row);
      row.querySelector("input").focus();
    };
    active.addEventListener("change", () => {
      if (active.checked && !periods.children.length) addPeriod();
      refresh();
    });
    addButton.addEventListener("click", addPeriod);
    cell.addEventListener("click", (event) => {
      if (event.target.closest("[data-remove-period]")) {
        event.target.closest(".admin-schedule-period").remove();
      }
    });
    refresh();
  });

  const staffForm = document.querySelector("[data-staff-form]");
  if (staffForm) {
    const updateStaffServices = () => {
      const salonIds = new Set(
        Array.from(staffForm.querySelectorAll("[data-staff-salon]:checked"))
          .map((input) => input.value)
      );
      staffForm.querySelectorAll("[data-staff-service]").forEach((label) => {
        const allowed = salonIds.has(label.dataset.salonId);
        label.hidden = !allowed;
        const checkbox = label.querySelector("input");
        if (!allowed) checkbox.checked = false;
      });
    };
    staffForm.querySelectorAll("[data-staff-salon]").forEach((input) => {
      input.addEventListener("change", updateStaffServices);
    });
    updateStaffServices();
  }

  const combobox = document.querySelector(".admin-customer-combobox");
  if (!combobox) return;

  const search = document.getElementById("customerSearch");
  const results = document.getElementById("customerResults");
  const customerId = document.getElementById("customer_id");
  const summary = document.getElementById("customerSummary");
  const fields = {
    name: document.getElementById("client_name"),
    phone: document.getElementById("client_phone"),
    email: document.getElementById("client_email"),
    language: document.getElementById("language"),
    phoneCountry: document.getElementById("phone_country"),
  };
  let timer;
  let controller;
  let activeIndex = -1;
  let currentCustomers = [];

  const closeResults = () => {
    results.hidden = true;
    search.setAttribute("aria-expanded", "false");
    activeIndex = -1;
  };

  const setActive = (index) => {
    const options = Array.from(results.querySelectorAll("[role=option]"));
    if (!options.length) return;
    activeIndex = (index + options.length) % options.length;
    options.forEach((option, optionIndex) => {
      option.classList.toggle("active", optionIndex === activeIndex);
      option.setAttribute("aria-selected", optionIndex === activeIndex ? "true" : "false");
    });
    options[activeIndex].scrollIntoView({ block: "nearest" });
  };

  const addSummaryRow = (list, label, value) => {
    if (value === null || value === undefined || value === "") return;
    const term = document.createElement("dt");
    term.textContent = label;
    const description = document.createElement("dd");
    description.textContent = value;
    list.append(term, description);
  };

  const showSummary = (customer) => {
    summary.replaceChildren();
    const heading = document.createElement("h2");
    heading.textContent = customer.name;
    const list = document.createElement("dl");
    addSummaryRow(list, "Telefone", customer.phone);
    addSummaryRow(list, "Email", customer.email);
    addSummaryRow(list, "Última visita", customer.last_visit);
    addSummaryRow(list, "Número de marcações", String(customer.total_bookings));
    addSummaryRow(list, "Observações importantes", customer.important_notes);
    summary.append(heading, list);
    summary.hidden = false;
  };

  const chooseCustomer = (customer) => {
    customerId.value = String(customer.id);
    search.value = customer.name;
    fields.name.value = customer.name;
    fields.phone.value = customer.phone;
    if (fields.phoneCountry) fields.phoneCountry.value = customer.phone_country || "PT";
    fields.email.value = customer.email;
    fields.language.value = customer.language;
    showSummary(customer);
    closeResults();
  };

  const chooseNewCustomer = () => {
    customerId.value = "";
    search.value = "";
    fields.name.value = "";
    fields.phone.value = "";
    if (fields.phoneCountry) fields.phoneCountry.value = "PT";
    fields.email.value = "";
    fields.language.value = "pt";
    summary.hidden = true;
    summary.replaceChildren();
    closeResults();
    fields.name.focus();
  };

  const resultButton = (customer, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "admin-customer-option";
    button.setAttribute("role", "option");
    button.setAttribute("aria-selected", "false");
    button.dataset.index = String(index);
    const name = document.createElement("strong");
    name.textContent = customer.name;
    const phone = document.createElement("span");
    phone.textContent = `📱 ${customer.phone}`;
    button.append(name, phone);
    if (customer.email) {
      const email = document.createElement("span");
      email.textContent = `✉ ${customer.email}`;
      button.append(email);
    }
    if (customer.last_visit) {
      const visit = document.createElement("span");
      visit.textContent = `Última visita: ${customer.last_visit}`;
      button.append(visit);
    }
    button.addEventListener("click", () => chooseCustomer(customer));
    return button;
  };

  const renderResults = (customers) => {
    currentCustomers = customers;
    results.replaceChildren();
    customers.forEach((customer, index) => {
      results.append(resultButton(customer, index));
    });
    if (!customers.length) {
      const createButton = document.createElement("button");
      createButton.type = "button";
      createButton.className = "admin-customer-option admin-new-customer-option";
      createButton.setAttribute("role", "option");
      createButton.setAttribute("aria-selected", "false");
      createButton.textContent = "Novo cliente";
      createButton.addEventListener("click", chooseNewCustomer);
      results.append(createButton);
    }
    results.hidden = false;
    search.setAttribute("aria-expanded", "true");
    activeIndex = -1;
  };

  const requestCustomers = async (query) => {
    controller?.abort();
    controller = new AbortController();
    try {
      const response = await fetch(
        `${combobox.dataset.searchUrl}?q=${encodeURIComponent(query)}`,
        { headers: { Accept: "application/json" }, signal: controller.signal }
      );
      if (!response.ok) throw new Error("Customer search failed");
      const payload = await response.json();
      renderResults(payload.results || []);
    } catch (error) {
      if (error.name !== "AbortError") closeResults();
    }
  };

  search.addEventListener("input", () => {
    customerId.value = "";
    summary.hidden = true;
    clearTimeout(timer);
    const query = search.value.trim();
    if (!query) {
      closeResults();
      return;
    }
    timer = setTimeout(() => requestCustomers(query), 180);
  });

  search.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeResults();
      return;
    }
    if (results.hidden) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setActive(activeIndex + (event.key === "ArrowDown" ? 1 : -1));
    } else if (event.key === "Enter" && activeIndex >= 0) {
      event.preventDefault();
      const option = results.querySelectorAll("[role=option]")[activeIndex];
      option?.click();
    }
  });

  document.addEventListener("click", (event) => {
    if (!combobox.contains(event.target)) closeResults();
  });
});
