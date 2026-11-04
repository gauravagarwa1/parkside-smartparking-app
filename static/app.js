const slotGrid = document.querySelector("#slot-grid");
const slotSelect = document.querySelector("#booking-slot");
let slots = [];

function showNotice(message, type = "success", admin = false) {
  const notice = document.querySelector(admin ? "#admin-notice" : "#notice");
  notice.textContent = message;
  notice.className = `notice ${type}`;
  notice.hidden = false;
  window.clearTimeout(notice.hideTimer);
  notice.hideTimer = window.setTimeout(() => { notice.hidden = true; }, 7000);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), ...options.headers },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(body.error?.message || "Something went wrong. Please try again.");
  }
  return body;
}

function renderSlots() {
  slotGrid.replaceChildren();
  slotSelect.replaceChildren();
  const free = slots.filter((slot) => slot.available);
  const prompt = document.createElement("option");
  prompt.value = "";
  prompt.textContent = free.length ? "Select an available space" : "No spaces available";
  prompt.disabled = true;
  prompt.selected = true;
  slotSelect.append(prompt);

  for (const slot of slots) {
    const card = document.createElement("div");
    card.className = `slot ${slot.status}`;
    const label = document.createElement("strong");
    label.textContent = slot.label;
    const status = document.createElement("span");
    status.textContent = slot.available ? "AVAILABLE" : slot.status.toUpperCase();
    card.append(label, status);
    slotGrid.append(card);
    if (slot.available) {
      const option = document.createElement("option");
      option.value = slot.id;
      option.textContent = `${slot.label} · Available`;
      slotSelect.append(option);
    }
  }
  document.querySelector("#slot-summary").textContent =
    `${free.length} of ${slots.length} spaces available`;
  document.querySelector("#book-button").disabled = free.length === 0;
}

async function loadSlots() {
  const result = await api("/api/slots");
  slots = result.slots;
  renderSlots();
}

async function loadAdmin() {
  const session = await api("/api/admin/session");
  const login = document.querySelector("#admin-login");
  const content = document.querySelector("#admin-content");
  login.hidden = session.authenticated;
  content.hidden = !session.authenticated;
  document.querySelector("#admin-login-form").hidden = !session.configured;
  document.querySelector("#admin-login-status").textContent = session.configured
    ? "Sign in to manage parking spaces and reservations."
    : "Admin access is not configured. Set ADMIN_PASSWORD in the server environment.";
  if (!session.authenticated) return;

  const [slotResult, bookingResult] = await Promise.all([
    api("/api/slots"),
    api("/api/bookings"),
  ]);
  slots = slotResult.slots;
  renderSlots();
  renderAdminSlots();
  renderBookings(bookingResult.bookings);
}

function renderAdminSlots() {
  const container = document.querySelector("#admin-slot-list");
  container.replaceChildren();
  for (const slot of slots) {
    const row = document.createElement("div");
    row.className = "admin-slot";
    const info = document.createElement("div");
    info.className = "slot-info";
    const title = document.createElement("strong");
    title.textContent = slot.label;
    const state = document.createElement("span");
    state.textContent = slot.status === "occupied"
      ? "Occupied · active booking"
      : slot.enabled ? "Enabled · available" : "Disabled";
    info.append(title, state);

    const actions = document.createElement("div");
    actions.className = "slot-actions";
    const labelInput = document.createElement("input");
    labelInput.value = slot.label;
    labelInput.maxLength = 30;
    labelInput.setAttribute("aria-label", `New label for ${slot.label}`);
    const save = document.createElement("button");
    save.type = "button";
    save.className = "button button-outline";
    save.textContent = "Save";
    save.addEventListener("click", async () => {
      try {
        await api(`/api/slots/${slot.id}`, {
          method: "PATCH",
          body: JSON.stringify({ label: labelInput.value }),
        });
        showNotice("Space updated.", "success", true);
        await loadAdmin();
      } catch (error) { showNotice(error.message, "error", true); }
    });
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "button button-outline";
    toggle.textContent = slot.enabled ? "Disable" : "Enable";
    toggle.addEventListener("click", async () => {
      try {
        await api(`/api/slots/${slot.id}`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: !slot.enabled }),
        });
        showNotice(slot.enabled ? "Space disabled." : "Space enabled.", "success", true);
        await loadAdmin();
      } catch (error) { showNotice(error.message, "error", true); }
    });
    actions.append(labelInput, save, toggle);
    row.append(info, actions);
    container.append(row);
  }
}

function renderBookings(bookings) {
  const body = document.querySelector("#booking-rows");
  body.replaceChildren();
  document.querySelector("#booking-count").textContent = bookings.length;
  document.querySelector("#no-bookings").hidden = bookings.length > 0;
  for (const booking of bookings) {
    const row = document.createElement("tr");
    const values = [
      booking.slot_label,
      booking.driver_name,
      booking.vehicle_registration,
      new Date(booking.created_at).toLocaleString(),
    ];
    for (const value of values) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    const statusCell = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = `status-pill ${booking.status}`;
    badge.textContent = booking.status;
    statusCell.append(badge);
    row.append(statusCell);

    const actionCell = document.createElement("td");
    if (booking.status === "active") {
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "button button-outline booking-cancel";
      cancel.textContent = "Cancel";
      cancel.setAttribute("aria-label", `Cancel booking for ${booking.slot_label}`);
      cancel.addEventListener("click", async () => {
        if (!window.confirm(`Cancel the active booking for ${booking.slot_label}?`)) return;
        try {
          const result = await api(
            `/api/bookings/${encodeURIComponent(booking.cancellation_reference)}`,
            { method: "DELETE" },
          );
          showNotice(result.message, "success", true);
          await loadAdmin();
        } catch (error) { showNotice(error.message, "error", true); }
      });
      actionCell.append(cancel);
    }
    row.append(actionCell);
    body.append(row);
  }
}

function viewFromLocation() {
  return window.location.hash === "#admin" ? "admin" : "driver";
}

async function activateView(view) {
  document.querySelectorAll(".tab").forEach((tab) => {
    const active = tab.dataset.view === view;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-pressed", String(active));
  });
  document.querySelector("#driver-view").hidden = view !== "driver";
  document.querySelector("#admin-view").hidden = view !== "admin";

  try {
    if (view === "admin") await loadAdmin();
    else await loadSlots();
  } catch (error) {
    showNotice(error.message, "error", view === "admin");
  }
}

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    const view = tab.dataset.view;
    const hash = view === "admin" ? "#admin" : "";
    if (window.location.hash !== hash) {
      window.history.pushState(null, "", `${window.location.pathname}${window.location.search}${hash}`);
    }
    activateView(view);
  });
});

window.addEventListener("popstate", () => activateView(viewFromLocation()));
window.addEventListener("hashchange", () => activateView(viewFromLocation()));

let refreshInProgress = false;
window.setInterval(async () => {
  if (document.hidden || refreshInProgress) return;
  refreshInProgress = true;
  try {
    if (viewFromLocation() === "admin") await loadAdmin();
    else await loadSlots();
  } catch (error) {
    showNotice(error.message, "error", viewFromLocation() === "admin");
  } finally {
    refreshInProgress = false;
  }
}, 5000);

document.querySelector("#refresh-slots").addEventListener("click", async () => {
  try { await loadSlots(); showNotice("Availability refreshed."); }
  catch (error) { showNotice(error.message, "error"); }
});
document.querySelector("#refresh-admin").addEventListener("click", async () => {
  try { await loadAdmin(); showNotice("Parking data refreshed.", "success", true); }
  catch (error) { showNotice(error.message, "error", true); }
});

document.querySelector("#admin-login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const password = new FormData(event.currentTarget).get("password");
  try {
    await api("/api/admin/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    });
    event.currentTarget.reset();
    await loadAdmin();
  } catch (error) {
    document.querySelector("#admin-login-status").textContent = error.message;
  }
});

document.querySelector("#admin-logout").addEventListener("click", async () => {
  try {
    await api("/api/admin/logout", { method: "POST" });
    await loadAdmin();
  } catch (error) { showNotice(error.message, "error", true); }
});

document.querySelector("#booking-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = new FormData(form);
  const slot = slots.find((item) => item.id === Number(data.get("slot_id")));
  if (!slot) { showNotice("Select an available space first.", "error"); return; }
  try {
    const result = await api("/api/bookings", {
      method: "POST",
      body: JSON.stringify({
        slot_id: slot.id,
        driver_name: data.get("driver_name"),
        vehicle_registration: data.get("vehicle_registration"),
      }),
    });
    const booking = result.booking;
    showNotice(
      `Booked ${booking.slot_label} for ${booking.driver_name}. Cancellation reference: ${booking.cancellation_reference}`,
      "success",
    );
    const copyReference = document.createElement("button");
    copyReference.type = "button";
    copyReference.className = "notice-copy";
    copyReference.textContent = "Copy reference";
    copyReference.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(booking.cancellation_reference);
        copyReference.textContent = "Copied";
        copyReference.disabled = true;
      } catch {
        copyReference.textContent = "Select reference to copy";
      }
    });
    document.querySelector("#notice").append(" ", copyReference);
    form.reset();
    await loadSlots();
  } catch (error) { showNotice(error.message, "error"); }
});

document.querySelector("#cancel-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const reference = new FormData(event.currentTarget).get("reference").trim();
  if (!reference) { showNotice("Enter your cancellation reference.", "error"); return; }
  try {
    const result = await api(`/api/bookings/${encodeURIComponent(reference)}`, { method: "DELETE" });
    showNotice(result.message, "success");
    event.currentTarget.reset();
    await loadSlots();
  } catch (error) { showNotice(error.message, "error"); }
});

document.querySelector("#add-slot-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const field = document.querySelector("#new-slot-label");
  try {
    await api("/api/slots", { method: "POST", body: JSON.stringify({ label: field.value }) });
    field.value = "";
    showNotice("Parking space added.", "success", true);
    await loadAdmin();
  } catch (error) { showNotice(error.message, "error", true); }
});

activateView(viewFromLocation());
