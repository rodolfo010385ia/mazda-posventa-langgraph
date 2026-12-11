/* Controlador ligero del panel: formularios con CSRF de doble envío y refresco por SSE. Sin dependencias. */
(function () {
  "use strict";

  function csrfToken() {
    var match = document.cookie.match(/(?:^|;\s*)panel_csrf=([^;]+)/);
    if (match) { return decodeURIComponent(match[1]); }
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  function replaceTarget(selector, html) {
    var target = selector ? document.querySelector(selector) : null;
    if (!target) { return; }
    var parsed = new DOMParser().parseFromString(html, "text/html");
    target.replaceChildren.apply(target, Array.prototype.slice.call(parsed.body.childNodes));
  }

  function refresh(selector) {
    var target = document.querySelector(selector);
    if (!target || !target.dataset.refresh) { return; }
    fetch(target.dataset.refresh, { headers: { "Accept": "text/html" }, credentials: "same-origin" })
      .then(function (response) { return response.text(); })
      .then(function (html) { replaceTarget(selector, html); })
      .catch(function () { /* el siguiente evento vuelve a intentarlo */ });
  }

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form.hasAttribute("data-panel-form")) { return; }
    event.preventDefault();
    var body = new FormData(form, event.submitter || undefined);
    var method = (form.dataset.method || form.getAttribute("method") || "POST").toUpperCase();
    fetch(form.getAttribute("action"), {
      method: method,
      body: body,
      credentials: "same-origin",
      headers: { "X-CSRF-Token": csrfToken(), "Accept": "text/html" }
    })
      .then(function (response) { return response.text(); })
      .then(function (html) { replaceTarget(form.dataset.target, html); })
      .catch(function () { replaceTarget(form.dataset.target, "<p>No fue posible contactar el panel.</p>"); });
  });

  if (window.EventSource) {
    var source = new EventSource("/events");
    ["thread_status", "inbox_changed", "autopilot_tick"].forEach(function (kind) {
      source.addEventListener(kind, function () {
        refresh("#threads");
        refresh("#inbox");
      });
    });
  }
})();
