/* Как открывать конфигурации внутри Telegram Mini App:
   обычная ссылка в WebView не сохраняет .ovpn. Сначала берём одноразовый
   подписанный URL (без cookie), затем просим Telegram сохранить файл через
   WebApp.downloadFile; если метод не поддержан — открываем тот же URL во
   внешнем браузере через WebApp.openLink. В обычном браузере ничего не
   перехватываем — работает обычное скачивание. */
(function () {
  "use strict";

  function webApp() {
    return window.Telegram && window.Telegram.WebApp;
  }

  function inTelegram() {
    var wa = webApp();
    return !!(wa && (wa.initData || (wa.platform && wa.platform !== "unknown")));
  }

  function ticketFor(href) {
    var url;
    try { url = new URL(href, location.href); } catch (err) { return Promise.reject(err); }
    if (/^\/i\/[^/]+\/config$/.test(url.pathname) || url.pathname.indexOf("/routes/download/") === 0) {
      return Promise.resolve({ url: url.href, fileName: "" });
    }
    var match = url.pathname.match(/^\/subscriptions\/([^/]+)\/config$/);
    if (!match) return Promise.reject(new Error("unsupported download"));
    return fetch("/subscriptions/" + encodeURIComponent(match[1]) + "/download-ticket", {
      credentials: "same-origin",
      headers: { "Accept": "application/json" }
    }).then(function (response) {
      if (!response.ok) throw new Error("ticket http " + response.status);
      return response.json();
    }).then(function (data) {
      if (!data || !data.ok || !data.url) {
        throw new Error((data && data.message) || "ticket failed");
      }
      return { url: new URL(data.url, location.href).href, fileName: data.file_name || "" };
    });
  }

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || (event.button !== undefined && event.button !== 0)) return;
    var anchor = event.target && event.target.closest
      ? event.target.closest("a[download][href]") : null;
    if (!anchor || !inTelegram()) return;
    var href = anchor.getAttribute("href") || "";
    if (!/\/config(?:\?|$)/.test(href) && href.indexOf("/routes/download/") === -1) return;
    var wa = webApp();
    event.preventDefault();

    ticketFor(href).then(function (info) {
      var fileName = anchor.getAttribute("download") || info.fileName || "profile.ovpn";
      if (typeof wa.downloadFile === "function") {
        try {
          wa.downloadFile({ url: info.url, file_name: fileName });
          return;
        } catch (err) {
          if (err && /PopupOpened|already opened/i.test(String(err))) return;
        }
      }
      if (typeof wa.openLink === "function") {
        try { wa.openLink(info.url); return; } catch (err) {}
      }
      window.location.href = info.url;
    }).catch(function () {
      try {
        if (wa && typeof wa.showAlert === "function") {
          wa.showAlert("Не удалось скачать файл. Обновите страницу и попробуйте ещё раз.");
        }
      } catch (err) {}
    });
  });

  function ready() {
    if (!inTelegram()) return;
    var wa = webApp();
    if (wa && typeof wa.ready === "function") {
      try { wa.ready(); } catch (err) {}
    }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready);
  else ready();
})();
