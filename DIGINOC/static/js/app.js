/* Interactive helpers: mobile sidebar toggle, notification dropdown, rejection modal */

document.addEventListener("DOMContentLoaded", () => {
  const sidebar = document.getElementById("sidebar");
  const menuBtn = document.getElementById("menuToggleBtn");
  if (sidebar && menuBtn) {
    menuBtn.addEventListener("click", () => {
      sidebar.classList.toggle("open");
    });
    document.addEventListener("click", (e) => {
      if (
        sidebar.classList.contains("open") &&
        !sidebar.contains(e.target) &&
        !menuBtn.contains(e.target)
      ) {
        sidebar.classList.remove("open");
      }
    });
  }

  // Notification dropdown loader
  const notifBtn = document.getElementById("notifToggleBtn");
  const notifDropdown = document.getElementById("notifDropdown");
  const notifList = document.getElementById("notifList");
  const notifBadge = document.getElementById("notifCountBadge");
  const markAllBtn = document.getElementById("markAllReadBtn");

  if (notifBtn && notifDropdown) {
    notifBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const willOpen = !notifDropdown.classList.contains("open");
      notifDropdown.classList.toggle("open");
      if (willOpen && notifList) {
        try {
          const res = await fetch("/api/notifications");
          if (res.ok) {
            const data = await res.json();
            renderNotifications(data.notifications || [], data.unread_count || 0);
          }
        } catch (_err) {
          /* ignore transient error */
        }
      }
    });

    document.addEventListener("click", (e) => {
      if (!notifDropdown.contains(e.target) && !notifBtn.contains(e.target)) {
        notifDropdown.classList.remove("open");
      }
    });
  }

  if (markAllBtn) {
    markAllBtn.addEventListener("click", async () => {
      const res = await fetch("/api/notifications/read-all", { method: "POST" });
      if (res.ok) {
        if (notifBadge) notifBadge.style.display = "none";
        document.querySelectorAll(".notif-item.unread").forEach((el) => el.classList.remove("unread"));
      }
    });
  }

  function renderNotifications(items, unreadCount) {
    if (!notifList) return;
    if (notifBadge) {
      notifBadge.textContent = String(unreadCount);
      notifBadge.style.display = unreadCount > 0 ? "inline-block" : "none";
    }
    if (!items.length) {
      notifList.innerHTML = '<div class="notif-item" style="color:#64748b;">No notifications yet.</div>';
      return;
    }
    notifList.innerHTML = items
      .map(
        (n) => `
        <div class="notif-item ${n.is_read ? "" : "unread"}">
          <div style="font-weight:700;color:#0f294a;">${escapeHtml(n.title)}</div>
          <div style="color:#334155;margin-top:2px;">${escapeHtml(n.message)}</div>
          <div style="color:#64748b;font-size:0.75rem;margin-top:4px;">${escapeHtml(n.created_at)}</div>
        </div>`
      )
      .join("");
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text || "";
    return div.innerHTML;
  }
});

// Shared Rejection Modal handlers
window.openRejectModal = function (actionUrl, studentLabel) {
  const modal = document.getElementById("rejectModal");
  const form = document.getElementById("rejectModalForm");
  const label = document.getElementById("rejectModalTarget");
  const remarksInput = document.getElementById("rejectModalRemarks");
  if (!modal || !form) return;
  form.action = actionUrl;
  if (label) label.textContent = studentLabel || "this application";
  if (remarksInput) remarksInput.value = "";
  modal.classList.add("open");
};

window.closeRejectModal = function () {
  const modal = document.getElementById("rejectModal");
  if (modal) modal.classList.remove("open");
};
