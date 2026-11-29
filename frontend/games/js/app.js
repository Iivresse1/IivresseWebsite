"use strict";

(function (root) {
  const $ = (selector, scope = document) => scope.querySelector(selector);
  const $$ = (selector, scope = document) => [...scope.querySelectorAll(selector)];

  class GameApp {
    constructor() {
      const pageGame = document.documentElement.dataset.leisureGame;
      this.currentGame = pageGame === "gomoku" || pageGame === "2048"
        ? pageGame
        : (location.hash.startsWith("#2048") ? "2048" : "gomoku");
      this.gomoku = new root.GomokuView({ onMessage: (text) => this.toast(text) });
      this.game2048 = new root.Game2048View({ onMessage: (text) => this.toast(text) });
      this.network = null;
      this.bindNavigation();
      this.bindOnline();
      this.bindCopy();
      this.showGame(this.currentGame);
    }

    bindNavigation() {
      $$("[data-game-link]").forEach((link) => {
        link.addEventListener("click", (event) => {
          event.preventDefault();
          this.showGame(link.dataset.gameLink);
        });
      });
    }

    showGame(game) {
      this.currentGame = game;
      $$("[data-view]").forEach((view) => {
        view.hidden = view.dataset.view !== game;
      });
      $$("[data-game-link]").forEach((link) => {
        if (link.dataset.gameLink === game) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      });
      document.title = game === "2048" ? "2048 / livresse" : "五子棋 / livresse";
      requestAnimationFrame(() => {
        if (game === "gomoku") this.gomoku.resize();
        $("#game-stage").focus({ preventScroll: true });
      });
    }

    bindOnline() {
      const createForm = $("[data-create-room]");
      const joinForm = $("[data-join-room]");
      const nameInput = $("[data-player-name-input]");
      const roomInput = $("[data-room-code]");
      const savedProfile = root.GameStorage.read(root.GameStorage.STORAGE_KEYS.profile, {});
      if (savedProfile.name) nameInput.value = savedProfile.name;

      const connect = (options) => {
        const name = nameInput.value.trim();
        root.GameStorage.write(root.GameStorage.STORAGE_KEYS.profile, { name });
        this.gomoku.setMode("online");
        if (this.network) this.network.close();
        this.network = new root.GameNetwork({
          onRoom: (payload) => {
            this.gomoku.connectNetwork(this.network);
            this.gomoku.setRoomState(payload);
          },
          onClose: () => this.gomoku.resetRoomUi(),
          onState: (payload) => {
            this.gomoku.applyNetworkState(payload);
            if (payload.message) this.toast(payload.message);
          },
          onRematch: (payload) => {
            if (payload.requestedBy !== this.gomoku.player) this.toast(payload.message);
            else this.toast("已申请新局，等待对方确认。");
          },
          onPresence: (payload) => {
            this.gomoku.updatePlayerNames(payload.players || [], payload.playerCount);
            if (payload.message) this.toast(payload.message);
            else if (payload.playerCount === 2) this.toast("对方已加入，黑棋先行。");
          },
          onError: (message) => {
            this.toast(message);
            $("[data-room-help]").textContent = message;
          },
          onStatus: (message) => {
            $("[data-room-help]").textContent = message;
          },
        });
        this.network.connect({
          ...options,
          socketUrl: root.GameNetwork.resolveSocketUrl(location),
        });
      };

      createForm.addEventListener("submit", (event) => {
        event.preventDefault();
        connect({ create: true, name: nameInput.value.trim() });
      });
      joinForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const code = roomInput.value.trim().toUpperCase();
        if (!/^[A-Z0-9]{6}$/.test(code)) {
          $("[data-room-help]").textContent = "房间码应为 6 位字母和数字。";
          roomInput.focus();
          return;
        }
        connect({ create: false, code, name: nameInput.value.trim() });
      });
      $("[data-leave-room]").addEventListener("click", () => {
        this.network?.leave();
        this.network = null;
        this.gomoku.resetRoomUi();
        $("[data-room-help]").textContent = "已离开房间。可以重新创建或加入。";
        this.toast("已离开房间");
      });
    }

    bindCopy() {
      $("[data-copy-room]").addEventListener("click", async () => {
        const code = this.gomoku.room;
        if (!code) return;
        const url = `${location.origin}${location.pathname}#gomoku?room=${code}`;
        try {
          await navigator.clipboard.writeText(url);
          this.toast("房间链接已复制");
        } catch {
          this.toast(`房间码：${code}`);
        }
      });
    }

    toast(message) {
      const toast = $("[data-toast]");
      toast.textContent = message;
      toast.hidden = false;
      clearTimeout(this.toastTimer);
      this.toastTimer = setTimeout(() => {
        toast.hidden = true;
      }, 2600);
    }
  }

  function start() {
    const app = new GameApp();
    const roomCode = new URLSearchParams(location.hash.split("?")[1] || "").get("room");
    if (roomCode === "2048") return;
    if (roomCode && /^[A-Z0-9]{6}$/i.test(roomCode)) {
      const input = $("[data-room-code]");
      input.value = roomCode.toUpperCase();
      requestAnimationFrame(() => $("[data-join-room]").requestSubmit());
    }
  }

  if (root.document?.readyState === "loading") {
    root.document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})(window);
