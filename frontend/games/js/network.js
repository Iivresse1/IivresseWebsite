"use strict";

(function (root) {
  class GameNetwork {
    static resolveSocketUrl({ protocol, host, hostname, port } = location) {
      const scheme = protocol === "https:" ? "wss:" : "ws:";
      const loopback = hostname === "127.0.0.1" || hostname === "localhost" || host.startsWith("[::1]");
      if (loopback && port === "8000") return `${scheme}//127.0.0.1:4173/ws`;
      if (port === "4173") return `${scheme}//${host}/ws`;
      return `${scheme}//${host}/games-ws/`;
    }

    constructor({ onRoom, onState, onRematch, onPresence, onError, onStatus, onClose } = {}) {
      this.onRoom = onRoom;
      this.onState = onState;
      this.onRematch = onRematch;
      this.onPresence = onPresence;
      this.onError = onError;
      this.onStatus = onStatus;
      this.onClose = onClose;
      this.socket = null;
      this.ready = false;
      this.code = "";
      this.player = 0;
      this.moveSequence = 0;
    }

    connect({ create = false, code = "", name = "", socketUrl } = {}) {
      this.close();
      const endpoint = socketUrl || this.resolveSocketUrl(location);
      const socket = new WebSocket(endpoint);
      this.socket = socket;
      this.onStatus?.("正在连接房间服务…");

      socket.addEventListener("open", () => {
        if (this.socket !== socket) return;
        this.onStatus?.("已连接，正在进入房间…");
        this.#send(create ? { type: "create", name } : { type: "join", code, name });
      });
      socket.addEventListener("message", (event) => {
        if (this.socket !== socket) return;
        this.#receive(event.data);
      });
      socket.addEventListener("close", () => {
        if (this.socket !== socket) return;
        this.ready = false;
        this.player = 0;
        this.onClose?.();
        this.onStatus?.("房间连接已断开，可以重新创建或加入。");
      });
      socket.addEventListener("error", () => {
        if (this.socket !== socket) return;
        this.onError?.("无法连接房间服务，请确认服务器正在运行。");
      });
    }

    move(x, y) {
      this.moveSequence += 1;
      this.#send({ type: "move", x, y, moveId: `mv-${this.moveSequence}` });
    }

    undo() {
      this.#send({ type: "undo" });
    }

    rematch() {
      this.#send({ type: "rematch" });
    }

    leave() {
      if (!this.socket) return;
      this.#send({ type: "leave" });
      this.close();
    }

    close() {
      const socket = this.socket;
      this.socket = null;
      this.ready = false;
      this.player = 0;
      this.code = "";
      if (socket && socket.readyState < WebSocket.CLOSING) socket.close(1000, "client closed");
    }

    #send(payload) {
      if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify(payload));
    }

    #receive(raw) {
      let payload;
      try {
        payload = JSON.parse(raw);
      } catch {
        this.onError?.("房间服务返回了无法识别的消息。");
        return;
      }

      switch (payload.type) {
        case "room":
          this.ready = true;
          this.code = payload.code || "";
          this.player = Number(payload.player) || 0;
          this.onRoom?.(payload);
          break;
        case "state":
          this.onState?.(payload);
          break;
        case "rematch":
          this.onRematch?.(payload);
          break;
        case "presence":
          this.onPresence?.(payload);
          break;
        case "error":
          this.onError?.(payload.message || "房间操作失败。", payload);
          break;
        default:
          break;
      }
    }
  }

  root.GameNetwork = GameNetwork;
})(window);
