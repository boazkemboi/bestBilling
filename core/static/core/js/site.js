(function () {
  "use strict";

  // Password visibility toggle: <button data-toggle-password="#id"><i class="bi bi-eye"></i></button>
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-toggle-password]");
    if (!btn) return;
    var input = document.querySelector(btn.getAttribute("data-toggle-password"));
    if (!input) return;
    var show = input.type === "password";
    input.type = show ? "text" : "password";
    btn.setAttribute("aria-pressed", show ? "true" : "false");
    var icon = btn.querySelector("i");
    if (icon) icon.className = show ? "bi bi-eye-slash" : "bi bi-eye";
  });

  // Toast helper. Uses textContent so message text can never inject HTML.
  window.BA = window.BA || {};
  window.BA.toast = function (message, kind) {
    var host = document.getElementById("ba-toasts");
    if (!host || !window.bootstrap) return;
    var el = document.createElement("div");
    el.className = "toast align-items-center border-0 text-bg-" + (kind || "dark");
    el.setAttribute("role", "status");
    el.innerHTML = '<div class="d-flex"><div class="toast-body"></div>' +
      '<button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button></div>';
    el.querySelector(".toast-body").textContent = message;
    host.appendChild(el);
    var t = new bootstrap.Toast(el, { delay: 5000 });
    el.addEventListener("hidden.bs.toast", function () { el.remove(); });
    t.show();
  };

  // Disable a submit button once after click to prevent double submissions.
  document.addEventListener("submit", function (e) {
    var btn = e.target.querySelector("[data-once]");
    if (btn) { btn.disabled = true; }
  });
})();
