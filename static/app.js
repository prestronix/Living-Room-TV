(function () {
  "use strict";

  var state = {
    activeTab: "search",
    discoverPage: 1,
    discoverTotalPages: 1,
    discoverItems: [],
    status: {
      connected: false,
      is_on: null,
      tv_name: "TV",
      last_launched: null
    }
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function addClass(el, cls) {
    if (!el) { return; }
    var classes = el.className ? el.className.split(" ") : [];
    if (classes.indexOf(cls) === -1) {
      classes.push(cls);
      el.className = classes.join(" ");
    }
  }

  function removeClass(el, cls) {
    if (!el || !el.className) { return; }
    var classes = el.className.split(" ");
    var next = [];
    var i;
    for (i = 0; i < classes.length; i++) {
      if (classes[i] && classes[i] !== cls) {
        next.push(classes[i]);
      }
    }
    el.className = next.join(" ");
  }

  function xhrJson(method, url, body, callback) {
    var req = new XMLHttpRequest();
    req.open(method, url, true);
    if (body !== null) {
      req.setRequestHeader("Content-Type", "application/json");
    }
    req.onreadystatechange = function () {
      if (req.readyState !== 4) { return; }
      var parsed = null;
      try {
        parsed = req.responseText ? JSON.parse(req.responseText) : {};
      } catch (e) {
        parsed = { detail: "Invalid response from server" };
      }
      if (req.status >= 200 && req.status < 300) {
        callback(null, parsed);
      } else {
        var msg = (parsed && parsed.detail) ? parsed.detail : ("Request failed (" + req.status + ")");
        callback(msg, parsed);
      }
    };
    req.onerror = function () {
      callback("Cannot reach Living Room TV server", null);
    };
    req.send(body !== null ? JSON.stringify(body) : null);
  }

  function escapeHtml(text) {
    if (text === null || text === undefined) { return ""; }
    return String(text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function updateStatusUI(data) {
    state.status = data || {};
    var dot = byId("status-dot");
    var label = byId("status-label");
    var resendBox = byId("resend-box");

    removeClass(dot, "dot-on");
    removeClass(dot, "dot-standby");
    removeClass(dot, "dot-offline");

    if (!data || !data.connected) {
      addClass(dot, "dot-offline");
      label.innerHTML = data && data.pairing_required ? "Pair TV" : "TV Offline";
    } else if (data.is_on) {
      addClass(dot, "dot-on");
      label.innerHTML = "TV On";
    } else {
      addClass(dot, "dot-standby");
      label.innerHTML = "TV Standby";
    }

    if (data && data.last_launched && data.last_launched.title) {
      removeClass(resendBox, "hidden");
    } else {
      addClass(resendBox, "hidden");
    }
  }

  function pollStatus() {
    xhrJson("GET", "/api/status", null, function (err, data) {
      if (!err && data) {
        updateStatusUI(data);
      } else {
        updateStatusUI({ connected: false });
      }
    });
  }

  function openRemoteSheet(title, subtitle) {
    if (title) {
      byId("sheet-title").innerHTML = escapeHtml(title);
    } else {
      byId("sheet-title").innerHTML = "TV Remote";
    }
    if (subtitle) {
      byId("sheet-subtitle").innerHTML = escapeHtml(subtitle);
    } else {
      byId("sheet-subtitle").innerHTML = state.status.connected ? "Connected" : "TV Offline";
    }
    removeClass(byId("remote-backdrop"), "hidden");
    removeClass(byId("remote-sheet"), "hidden");
  }

  function closeRemoteSheet() {
    addClass(byId("remote-backdrop"), "hidden");
    addClass(byId("remote-sheet"), "hidden");
  }

  function launchTitle(item, serviceObj) {
    var serviceKey = serviceObj.service;
    var serviceName = serviceObj.name || serviceKey;
    var launchMsg = state.status.is_on ? ("Opening " + serviceName + "...") : ("Waking TV and opening " + serviceName + "...");
    openRemoteSheet(item.title, launchMsg);

    var payload = {
      tmdb_id: item.tmdb_id,
      media_type: item.media_type,
      title: item.title,
      year: item.year || "",
      poster_path: item.poster_path || "",
      service: serviceKey,
      deep_link: item.deep_link || null
    };

    xhrJson("POST", "/api/launch", payload, function (err, res) {
      if (err) {
        byId("sheet-subtitle").innerHTML = escapeHtml(err);
      } else if (res && res.is_fallback) {
        byId("sheet-subtitle").innerHTML = escapeHtml("Opened " + serviceName + " home screen");
      } else {
        byId("sheet-subtitle").innerHTML = escapeHtml("Playing on " + serviceName);
      }
      pollStatus();
      if (!byId("search-input").value) {
        loadRecentLaunches();
      }
    });
  }

  function renderCards(container, items, isRecentMode) {
    container.innerHTML = "";
    if (!items || items.length === 0) {
      container.innerHTML = '<div class="section-subtitle" style="padding: 8px;">No matching titles found on your subscriptions.</div>';
      return;
    }

    var i, j;
    for (i = 0; i < items.length; i++) {
      (function (item) {
        var card = document.createElement("div");
        card.className = "media-card";

        var inner = document.createElement("div");
        inner.className = "media-card-inner";

        var posterWrap = document.createElement("div");
        posterWrap.className = "poster-wrap";
        if (item.poster_url) {
          var img = document.createElement("img");
          img.className = "poster-img";
          img.src = item.poster_url;
          img.alt = item.title || "";
          posterWrap.appendChild(img);
        } else {
          var placeholder = document.createElement("div");
          placeholder.className = "poster-placeholder";
          placeholder.innerHTML = escapeHtml(item.title || "No Poster");
          posterWrap.appendChild(placeholder);
        }

        var body = document.createElement("div");
        body.className = "card-body";

        var topInfo = document.createElement("div");
        var titleEl = document.createElement("div");
        titleEl.className = "card-title";
        titleEl.innerHTML = escapeHtml(item.title || "Untitled");

        var metaEl = document.createElement("div");
        metaEl.className = "card-meta";
        var typeLabel = item.media_type === "tv" ? "TV Show" : "Movie";
        metaEl.innerHTML = escapeHtml((item.year ? item.year + " · " : "") + typeLabel);

        topInfo.appendChild(titleEl);
        topInfo.appendChild(metaEl);

        var btnsWrap = document.createElement("div");
        btnsWrap.className = "watch-buttons";

        var services = item.services;
        if (isRecentMode && (!services || services.length === 0) && item.service) {
          services = [{ service: item.service, name: serviceDisplayName(item.service) }];
        }
        services = services || [];

        for (j = 0; j < services.length; j++) {
          (function (svc) {
            var btn = document.createElement("button");
            btn.type = "button";
            btn.className = "watch-btn svc-" + svc.service;
            btn.innerHTML = "&#9654; Watch on " + escapeHtml(svc.name || svc.service);
            btn.onclick = function () {
              launchTitle(item, svc);
            };
            btnsWrap.appendChild(btn);
          })(services[j]);
        }

        body.appendChild(topInfo);
        body.appendChild(btnsWrap);
        inner.appendChild(posterWrap);
        inner.appendChild(body);
        card.appendChild(inner);
        container.appendChild(card);
      })(items[i]);
    }
  }

  function serviceDisplayName(key) {
    if (key === "netflix") { return "Netflix"; }
    if (key === "prime") { return "Prime Video"; }
    if (key === "paramount") { return "Paramount+"; }
    if (key === "disney") { return "Disney+"; }
    if (key === "hulu") { return "Hulu"; }
    return key;
  }

  function loadRecentLaunches() {
    var msg = byId("search-status-msg");
    var resultsEl = byId("search-results");
    var footerEl = byId("search-filtered-footer");
    msg.innerHTML = "Recently Launched";
    addClass(footerEl, "hidden");

    xhrJson("GET", "/api/recent", null, function (err, data) {
      if (err) {
        resultsEl.innerHTML = '<div class="section-subtitle" style="padding: 8px;">' + escapeHtml(err) + "</div>";
        return;
      }
      var items = (data && data.results) ? data.results : [];
      if (items.length === 0) {
        resultsEl.innerHTML = '<div class="section-subtitle" style="padding: 8px;">Search for a movie or show above to watch on your TV.</div>';
        return;
      }
      renderCards(resultsEl, items, true);
    });
  }

  function runSearch() {
    var query = byId("search-input").value.replace(/^\s+|\s+$/g, "");
    var msg = byId("search-status-msg");
    var resultsEl = byId("search-results");
    var footerEl = byId("search-filtered-footer");

    if (!query) {
      loadRecentLaunches();
      return;
    }

    msg.innerHTML = "Searching...";
    addClass(footerEl, "hidden");
    resultsEl.innerHTML = "";

    xhrJson("GET", "/api/search?q=" + encodeURIComponent(query), null, function (err, data) {
      if (err) {
        msg.innerHTML = "Search unavailable";
        resultsEl.innerHTML = '<div class="section-subtitle" style="padding: 8px;">' + escapeHtml(err) + "</div>";
        return;
      }
      var items = (data && data.results) ? data.results : [];
      var filteredCount = (data && data.filtered_out_count) ? data.filtered_out_count : 0;
      msg.innerHTML = 'Results for "' + escapeHtml(query) + '"';
      renderCards(resultsEl, items, false);

      if (filteredCount > 0) {
        footerEl.innerHTML = escapeHtml(filteredCount + " title(s) on other services or rent/buy were hidden.");
        removeClass(footerEl, "hidden");
      } else {
        addClass(footerEl, "hidden");
      }
    });
  }

  function loadDiscover(reset) {
    if (reset) {
      state.discoverPage = 1;
      state.discoverItems = [];
    }
    var mediaType = byId("discover-type").value;
    var category = byId("discover-category").value;
    var msgEl = byId("discover-status-msg");
    var resultsEl = byId("discover-results");
    var loadMoreBtn = byId("discover-load-more");

    msgEl.innerHTML = "Loading...";
    removeClass(msgEl, "hidden");
    addClass(loadMoreBtn, "hidden");

    var url = "/api/discover?media_type=" + encodeURIComponent(mediaType) +
              "&category=" + encodeURIComponent(category) +
              "&page=" + encodeURIComponent(state.discoverPage);

    xhrJson("GET", url, null, function (err, data) {
      if (err) {
        msgEl.innerHTML = escapeHtml(err);
        return;
      }
      addClass(msgEl, "hidden");
      var newItems = (data && data.results) ? data.results : [];
      state.discoverTotalPages = (data && data.total_pages) ? data.total_pages : 1;
      var i;
      for (i = 0; i < newItems.length; i++) {
        state.discoverItems.push(newItems[i]);
      }
      renderCards(resultsEl, state.discoverItems, false);

      if (state.discoverPage < state.discoverTotalPages && newItems.length > 0) {
        removeClass(loadMoreBtn, "hidden");
      } else {
        addClass(loadMoreBtn, "hidden");
      }
    });
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    if (tabName === "search") {
      addClass(byId("tab-search-btn"), "active");
      removeClass(byId("tab-discover-btn"), "active");
      addClass(byId("view-search"), "active");
      removeClass(byId("view-discover"), "active");
    } else {
      addClass(byId("tab-discover-btn"), "active");
      removeClass(byId("tab-search-btn"), "active");
      addClass(byId("view-discover"), "active");
      removeClass(byId("view-search"), "active");
      if (state.discoverItems.length === 0) {
        loadDiscover(true);
      }
    }
  }

  function sendRemoteKey(key) {
    xhrJson("POST", "/api/remote/key", { key: key }, function (err) {
      if (err) {
        byId("sheet-subtitle").innerHTML = escapeHtml(err);
      } else {
        pollStatus();
      }
    });
  }

  function bindEvents() {
    byId("tab-search-btn").onclick = function () { switchTab("search"); };
    byId("tab-discover-btn").onclick = function () { switchTab("discover"); };

    byId("power-btn").onclick = function () {
      sendRemoteKey("POWER");
    };

    byId("open-remote-btn").onclick = function () {
      var last = state.status && state.status.last_launched;
      openRemoteSheet(last && last.title ? last.title : "TV Remote", state.status.connected ? "Connected" : "TV Offline");
    };

    byId("close-remote-btn").onclick = closeRemoteSheet;
    byId("remote-backdrop").onclick = closeRemoteSheet;

    byId("search-form").onsubmit = function () {
      runSearch();
      return false;
    };

    var searchInput = byId("search-input");
    var clearBtn = byId("search-clear-btn");

    searchInput.oninput = function () {
      if (searchInput.value) {
        removeClass(clearBtn, "hidden");
      } else {
        addClass(clearBtn, "hidden");
        loadRecentLaunches();
      }
    };

    clearBtn.onclick = function () {
      searchInput.value = "";
      addClass(clearBtn, "hidden");
      loadRecentLaunches();
      searchInput.focus();
    };

    byId("discover-type").onchange = function () { loadDiscover(true); };
    byId("discover-category").onchange = function () { loadDiscover(true); };
    byId("discover-load-more").onclick = function () {
      state.discoverPage += 1;
      loadDiscover(false);
    };

    byId("resend-btn").onclick = function () {
      byId("sheet-subtitle").innerHTML = "Re-sending title...";
      xhrJson("POST", "/api/launch/resend", {}, function (err) {
        if (err) {
          byId("sheet-subtitle").innerHTML = escapeHtml(err);
        } else {
          byId("sheet-subtitle").innerHTML = "Re-sent title to TV";
        }
        pollStatus();
      });
    };

    var remoteButtons = document.querySelectorAll("[data-key]");
    var i;
    for (i = 0; i < remoteButtons.length; i++) {
      (function (btn) {
        btn.onclick = function () {
          sendRemoteKey(btn.getAttribute("data-key"));
        };
      })(remoteButtons[i]);
    }
  }

  function init() {
    bindEvents();
    pollStatus();
    loadRecentLaunches();
    setInterval(pollStatus, 5000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
