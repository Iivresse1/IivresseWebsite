function bindSwipeRow(row, face, primary, toggle, actions, isBusy = () => false) {
  let drag = null;
  let suppressClick = false;

  function setOpen(open) {
    if (open && document.activeElement === primary) toggle.focus();
    row.classList.toggle('swipe-open', open);
    toggle.setAttribute('aria-expanded', String(open));
    primary.inert = open;
    actions.inert = !open;
  }

  setOpen(false);
  toggle.addEventListener('click', () => setOpen(actions.inert));
  row.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || actions.inert) return;
    toggle.focus();
    setOpen(false);
  });
  face.addEventListener('pointerdown', (event) => {
    if (!event.isPrimary || event.button !== 0 || isBusy()) return;
    suppressClick = false;
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, active: false };
  });
  face.addEventListener('pointermove', (event) => {
    if (drag?.id !== event.pointerId) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!drag.active) {
      if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return;
      if (Math.abs(dx) <= Math.abs(dy)) {
        drag = null;
        return;
      }
      drag.active = true;
      suppressClick = true;
      face.setPointerCapture(event.pointerId);
      row.classList.add('swipe-dragging');
    }
    const width = actions.offsetWidth;
    const offset = Math.min(0, Math.max(-width, (actions.inert ? 0 : -width) + dx));
    face.style.setProperty('--swipe-drag-offset', `${offset}px`);
  });
  function finishDrag(event) {
    if (drag?.id !== event.pointerId) return;
    if (drag.active && event.type === 'pointerup') {
      const dx = event.clientX - drag.x;
      if (Math.abs(dx) >= 32) setOpen(dx < 0);
    }
    drag = null;
    row.classList.remove('swipe-dragging');
    face.style.removeProperty('--swipe-drag-offset');
  }
  face.addEventListener('pointerup', finishDrag);
  face.addEventListener('pointercancel', finishDrag);
  face.addEventListener('lostpointercapture', (event) => {
    if (event.target === face) finishDrag(event);
  });
  face.addEventListener('pointerleave', () => {
    if (!drag?.active) drag = null;
  });
  face.addEventListener('click', (event) => {
    if (!suppressClick || event.detail === 0) return;
    event.preventDefault();
    event.stopPropagation();
    suppressClick = false;
  }, { capture: true });
}
