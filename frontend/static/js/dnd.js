/**
 * CADENCE Drag-and-Drop Utility (SortableJS wrapper for squad board)
 */
(function () {
  function notify(title, message, type) {
    if (window.CadenceToast && typeof window.CadenceToast.show === "function") {
      window.CadenceToast.show({ title: title, message: message, type: type });
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    const sortableLists = document.querySelectorAll(".sortable-list");
    sortableLists.forEach(function (list) {
      Sortable.create(list, {
        group: "squads",
        animation: 150,
        ghostClass: "opacity-50",
        onEnd: function (evt) {
          if (evt.from === evt.to) return;
          const cadetId = evt.item.dataset.cadetId;
          const newSquadId = evt.to.id.replace("squad-", "");
          const csrfMeta = document.querySelector('meta[name="csrf-token"]');
          const csrfToken = csrfMeta ? csrfMeta.content : "";

          fetch("/api/cadets/" + cadetId + "/move", {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": csrfToken
            },
            body: JSON.stringify({ to_squad_id: newSquadId })
          })
            .then(async function (r) {
              let data = {};
              try {
                data = await r.json();
              } catch (_e) {
                data = {};
              }
              if (!r.ok || !data.success) {
                const msg =
                  (data.error && data.error.message) ||
                  data.detail ||
                  "Failed to move cadet";
                notify("Move Rejected", msg, "error");
                evt.item.remove();
                evt.from.insertBefore(evt.item, evt.from.children[evt.oldIndex] || null);
                return;
              }
              notify("Squad Updated", "Cadet moved successfully.", "success");
            })
            .catch(function () {
              notify("Network Error", "Could not move cadet. Reverted change.", "error");
              evt.item.remove();
              evt.from.insertBefore(evt.item, evt.from.children[evt.oldIndex] || null);
            });
        }
      });
    });
  });
})();
