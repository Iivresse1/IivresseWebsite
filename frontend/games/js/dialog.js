"use strict";

(function (root) {
  const dialog = document.querySelector("[data-confirm-dialog]");
  const title = dialog.querySelector("[data-confirm-title]");
  const copy = dialog.querySelector("[data-confirm-copy]");
  let confirmAction = null;

  dialog.addEventListener("close", () => {
    const shouldConfirm = dialog.returnValue === "confirm";
    const action = confirmAction;
    confirmAction = null;
    if (shouldConfirm) action?.();
  });

  root.GameConfirm = {
    open({ title: nextTitle, copy: nextCopy, onConfirm }) {
      title.textContent = nextTitle;
      copy.textContent = nextCopy;
      confirmAction = onConfirm;
      dialog.returnValue = "cancel";
      if (dialog.open) dialog.close("cancel");
      dialog.showModal();
    },
  };
})(window);
