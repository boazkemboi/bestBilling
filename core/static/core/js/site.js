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

  var installButton = document.querySelector("[data-pwa-install]");
  var installDialog = document.querySelector("[data-pwa-ios-dialog]");
  var deferredInstallPrompt = null;
  var userAgent = window.navigator.userAgent || "";
  var isIOS = /iPad|iPhone|iPod/.test(userAgent) ||
    (window.navigator.platform === "MacIntel" && window.navigator.maxTouchPoints > 1);
  var isIOSSafari = isIOS && /Safari/.test(userAgent) &&
    !/(CriOS|FxiOS|EdgiOS|OPiOS|DuckDuckGo|GSA)/.test(userAgent);
  var isMacSafari = !isIOS && /Macintosh/.test(userAgent) && /Safari/.test(userAgent) &&
    !/(Chrome|Chromium|Edg|OPR)/.test(userAgent);
  var isSafariInstallGuide = isIOSSafari || isMacSafari;
  var isStandalone = (window.matchMedia &&
    window.matchMedia("(display-mode: standalone)").matches) ||
    window.navigator.standalone === true;

  if ("serviceWorker" in window.navigator) {
    window.addEventListener("load", function () {
      window.navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function (error) {
        console.error("BestAllies service worker registration failed:", error);
      });
    });
  }

  if (installButton) {
    function hideInstallButton() {
      installButton.hidden = true;
    }

    if (isStandalone) {
      hideInstallButton();
    } else if (isSafariInstallGuide && installDialog) {
      installButton.textContent = "How to install";
      installButton.hidden = false;
      var iosSteps = installDialog.querySelector("[data-pwa-ios-steps]");
      var macSteps = installDialog.querySelector("[data-pwa-mac-steps]");
      var dialogTitle = installDialog.querySelector("[data-pwa-install-title]");
      if (iosSteps) iosSteps.hidden = !isIOSSafari;
      if (macSteps) macSteps.hidden = !isMacSafari;
      if (dialogTitle && isMacSafari) dialogTitle.textContent = "Add BestAllies to your Dock";
      installButton.addEventListener("click", function () {
        if (typeof installDialog.showModal === "function") {
          installDialog.showModal();
        } else {
          installDialog.setAttribute("open", "");
        }
      });
    }

    window.addEventListener("beforeinstallprompt", function (event) {
      if (isStandalone) return;
      event.preventDefault();
      deferredInstallPrompt = event;
      installButton.textContent = "Install app";
      installButton.hidden = false;
    });

    window.addEventListener("appinstalled", hideInstallButton);

    installButton.addEventListener("click", async function () {
      if (!deferredInstallPrompt) return;

      var installPrompt = deferredInstallPrompt;
      deferredInstallPrompt = null;
      hideInstallButton();
      try {
        await installPrompt.prompt();
        var choice = await installPrompt.userChoice;
        if (choice.outcome === "accepted") hideInstallButton();
      } catch (error) {
        console.error("BestAllies app installation prompt failed:", error);
      }
    });
  }
})();
