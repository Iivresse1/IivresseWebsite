"use strict";

(function (root) {
  const { GomokuGame } = root.GomokuGame;
  const { read, write, STORAGE_KEYS } = root.GameStorage;
  const SIZE = 15;
  const PADDING = 38;
  const COLOR = {
    board: "#d9c49d",
    boardDark: "#c5ad83",
    line: "rgba(59, 48, 28, .66)",
    star: "#544326",
    black: "#1c211f",
    blackRim: "#0a0d0c",
    white: "#f5f0e5",
    whiteRim: "#bbb5a5",
  };

  class GomokuView {
    constructor({ onMessage }) {
      this.canvas = document.querySelector("#gomoku-board");
      this.ctx = this.canvas.getContext("2d");
      this.meta = document.querySelector("[data-board-meta]");
      this.turnLabel = document.querySelector("[data-turn-label]");
      this.turnDisplay = document.querySelector("[data-turn-display]");
      this.statusLight = document.querySelector("[data-status-light]");
      this.undoButton = document.querySelector("[data-gomoku-undo]");
      this.undoLabel = document.querySelector("[data-gomoku-undo-label]");
      this.focusPoint = { x: 7, y: 7 };
      this.resetButton = document.querySelector("[data-gomoku-reset]");
      this.message = document.querySelector("[data-game-message]");
      this.playerRows = [1, 2].map((id) => document.querySelector(`[data-player-row="${id}"]`));
      this.playerNames = [1, 2].map((id) => document.querySelector(`[data-player-name="${id}"]`));
      this.playerDetails = [1, 2].map((id) => document.querySelector(`[data-player-detail="${id}"]`));
      this.playerStates = [1, 2].map((id) => document.querySelector(`[data-player-state="${id}"]`));
      this.modeButtons = [...document.querySelectorAll("[data-gomoku-mode]")];
      this.roomSetup = document.querySelector("[data-room-setup]");
      this.roomActive = document.querySelector("[data-room-active]");
      this.onMessage = onMessage;
      this.mode = "local";
      this.network = null;
      this.player = 0;
      this.room = "";
      this.hover = null;
      this.game = this.loadGame();
      this.bind();
      this.resize();
      this.render();
    }

    loadGame() {
      const saved = read(STORAGE_KEYS.gomoku);
      if (!saved) return new GomokuGame();
      try {
        return GomokuGame.restore(saved);
      } catch {
        return new GomokuGame();
      }
    }

    bind() {
      this.canvas.addEventListener("pointermove", (event) => {
        if (this.mode === "online" && this.player === 0) return;
        this.hover = this.pointFromEvent(event);
        this.paint();
      });
      this.canvas.addEventListener("pointerleave", () => {
        this.hover = null;
        this.paint();
      });
      this.canvas.addEventListener("keydown", (event) => {
        const moves = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] };
        if (moves[event.key]) {
          event.preventDefault();
          const [dx, dy] = moves[event.key];
          this.focusPoint.x = Math.max(0, Math.min(SIZE - 1, this.focusPoint.x + dx));
          this.focusPoint.y = Math.max(0, Math.min(SIZE - 1, this.focusPoint.y + dy));
          this.hover = { ...this.focusPoint };
          this.canvas.setAttribute("aria-label", `五子棋棋盘，第 ${this.focusPoint.y + 1} 行第 ${this.focusPoint.x + 1} 列`);
          this.paint();
          return;
        }
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          const point = this.focusPoint;
          if (this.game.cells[point.y][point.x] || this.game.winner) return;
          if (this.mode === "online") return this.playOnline(point.x, point.y);
          this.playLocal(point.x, point.y);
        }
      });
      this.canvas.addEventListener("focus", () => {
        this.hover = { ...this.focusPoint };
        this.paint();
      });
      this.canvas.addEventListener("blur", () => {
        this.hover = null;
        this.paint();
      });
      this.canvas.addEventListener("click", (event) => {
        const point = this.pointFromEvent(event);
        if (!point || this.game.winner) return;
        this.focusPoint = point;
        if (this.mode === "online") return this.playOnline(point.x, point.y);
        this.playLocal(point.x, point.y);
      });
      window.addEventListener("resize", () => this.resize());
      this.modeButtons.forEach((button) => {
        button.addEventListener("click", () => this.setMode(button.dataset.gomokuMode));
      });
      this.undoButton.addEventListener("click", () => {
        if (this.mode === "online") return this.network?.undo();
        this.undoLocal();
      });
      this.resetButton.addEventListener("click", () => this.requestReset());
    }

    setMode(mode) {
      if (this.mode === mode) return;
      this.mode = mode;
      this.modeButtons.forEach((button) => button.classList.toggle("is-active", button.dataset.gomokuMode === mode));
      document.querySelector("[data-online-panel]").hidden = mode !== "online";
      this.roomSetup.hidden = false;
      this.roomActive.hidden = true;
      this.playerNames[0].textContent = mode === "online" ? "等待玩家" : "黑棋";
      this.playerNames[1].textContent = mode === "online" ? "等待玩家" : "白棋";
      this.playerDetails[0].textContent = mode === "online" ? "联机 · 黑棋" : "本地 · 黑棋";
      this.playerDetails[1].textContent = mode === "online" ? "联机 · 白棋" : "本地 · 白棋";
      this.undoLabel.textContent = mode === "online" ? "撤回我的棋子" : "撤销一步";
      if (mode === "local" && this.network) {
        this.network.close();
        this.network = null;
        this.player = 0;
        this.room = "";
        this.game = new GomokuGame();
      }
      this.say(mode === "online" ? "创建房间，或输入朋友发来的房间码。" : "本地对弈，黑棋先行。");
      this.render();
    }

    playLocal(x, y) {
      const result = this.game.play(x, y);
      if (!result.ok) return this.say(result.reason === "occupied" ? "这里已经有棋子了。" : "这一手不能落下。");
      this.persist();
      this.render();
      if (this.game.winner === 1 || this.game.winner === 2) {
        this.say(this.game.winner === 1 ? "黑棋连成五子，赢了。" : "白棋连成五子，赢了。");
        this.celebrate();
      } else if (this.game.winner === 3) {
        this.say("棋盘已满，本局和棋。");
      }
    }

    playOnline(x, y) {
      if (!this.network?.ready) return this.say("正在连接房间服务，请稍候。");
      if (!this.player) return this.say("你正在观战，不能落子。");
      if (this.player !== this.game.turn) return this.say("还没轮到你落子。");
      if (this.game.cells[y][x]) return this.say("这里已经有棋子了。");
      this.network.move(x, y);
    }

    undoLocal() {
      if (!this.game.moves.length) return;
      this.game.undo();
      this.persist();
      this.render();
      this.say("已撤回上一步。");
    }

    requestReset() {
      if (this.mode === "online") {
        if (!this.network?.ready) return this.say("还没有连接到房间。");
        if (this.game.winner) return this.network.rematch();
        return this.say("联机对局进行中，双方同意后可开新局。");
      }
      if (!this.game.moves.length) {
        this.game.reset();
        this.persist();
        this.render();
        return;
      }
      root.GameConfirm.open({
        title: "重新开局？",
        copy: "当前棋局会被清空，黑棋重新先行。",
        onConfirm: () => {
          this.game.reset();
          this.persist();
          this.render();
          this.say("棋盘已清空，黑棋先行。");
        },
      });
    }

    connectNetwork(network) {
      this.network = network;
      this.room = network.code || "";
    }

    setRoomState(payload) {
      if (!payload?.state) return;
      this.game = GomokuGame.restore(payload.state);
      this.player = payload.player || 0;
      this.room = payload.code || "";
      this.mode = "online";
      this.modeButtons.forEach((button) => button.classList.toggle("is-active", button.dataset.gomokuMode === "online"));
      document.querySelector("[data-online-panel]").hidden = false;
      this.undoLabel.textContent = "撤回我的棋子";
      const players = payload.players || [];
      this.playerDetails[0].textContent = "联机 · 黑棋";
      this.playerDetails[1].textContent = "联机 · 白棋";
      this.updatePlayerNames(players, payload.playerCount);
      this.render();
      this.undoLabel.textContent = "撤回我的棋子";
      this.roomSetup.hidden = true;
      this.roomActive.hidden = false;
      document.querySelector("[data-active-code]").textContent = this.room || "------";
      document.querySelector("[data-copy-room]").hidden = false;
      this.say(payload.playerCount === 2 ? "对局已就绪，黑棋先行。" : "房间已创建，等待另一位玩家加入。");
    }

    applyNetworkState(payload) {
      if (payload.players) this.updatePlayerNames(payload.players, payload.playerCount);
      this.game = GomokuGame.restore(payload.state);
      this.render();
      if (this.game.winner === 1 || this.game.winner === 2) {
        this.say(this.game.winner === this.player ? "你连成五子，赢了。" : `${this.game.winner === 1 ? "黑棋" : "白棋"}连成五子，赢了。`);
        this.celebrate();
      } else {
        this.say(payload.message || (this.game.turn === this.player ? "轮到你了。" : "等待对方落子。"));
      }
    }

    updatePlayerNames(players, playerCount = 0) {
      const names = ["等待加入", "等待加入"];
      players.forEach((entry) => {
        if (entry.name) names[entry.id - 1] = entry.name;
      });
      this.playerNames[0].textContent = names[0];
      this.playerNames[1].textContent = names[1];
      this.updateRoomRole(Math.max(players.filter((entry) => entry.name).length, playerCount));
    }

    updateRoomRole(playerCount) {
      document.querySelector("[data-room-role]").textContent = this.player
        ? `你是 ${this.player === 1 ? "黑棋" : "白棋"} · ${playerCount >= 2 ? "对局已就绪" : "等待另一位玩家"}`
        : "观战席 · 对局已满";
    }

    resetRoomUi() {
      this.player = 0;
      this.room = "";
      this.roomSetup.hidden = false;
      this.roomActive.hidden = true;
      document.querySelector("[data-copy-room]").hidden = true;
      this.playerNames[0].textContent = "等待玩家";
      this.playerNames[1].textContent = "等待玩家";
      this.game = new GomokuGame();
      this.render();
    }

    resize() {
      const rect = this.canvas.getBoundingClientRect();
      const size = Math.max(280, Math.min(rect.width || 720, 720));
      const ratio = window.devicePixelRatio || 1;
      this.canvas.width = Math.round(size * ratio);
      this.canvas.height = Math.round(size * ratio);
      this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      this.canvasSize = size;
      this.paint();
    }

    pointFromEvent(event) {
      const rect = this.canvas.getBoundingClientRect();
      const scale = rect.width ? this.canvasSize / rect.width : 1;
      const x = (event.clientX - rect.left) * scale;
      const y = (event.clientY - rect.top) * scale;
      const spacing = (this.canvasSize - PADDING * 2) / (SIZE - 1);
      const column = Math.round((x - PADDING) / spacing);
      const row = Math.round((y - PADDING) / spacing);
      if (column < 0 || column >= SIZE || row < 0 || row >= SIZE) return null;
      if (Math.hypot(x - (PADDING + column * spacing), y - (PADDING + row * spacing)) > spacing * 0.48) return null;
      return { x: column, y: row };
    }

    paint() {
      if (!this.canvasSize) return;
      const size = this.canvasSize;
      const spacing = (size - PADDING * 2) / (SIZE - 1);
      const ctx = this.ctx;

      ctx.clearRect(0, 0, size, size);
      const gradient = ctx.createLinearGradient(0, 0, size, size);
      gradient.addColorStop(0, COLOR.board);
      gradient.addColorStop(0.52, "#d2bc92");
      gradient.addColorStop(1, COLOR.boardDark);
      ctx.fillStyle = gradient;
      ctx.fillRect(0, 0, size, size);

      ctx.strokeStyle = "rgba(255,255,255,.19)";
      ctx.lineWidth = 1;
      for (let index = 0; index < 9; index += 1) {
        const y = 16 + index * size / 8;
        ctx.beginPath();
        ctx.moveTo(0, y);
        ctx.bezierCurveTo(size * .24, y - 5, size * .67, y + 5, size, y - 1);
        ctx.stroke();
      }

      ctx.strokeStyle = COLOR.line;
      ctx.lineWidth = 1;
      for (let index = 0; index < SIZE; index += 1) {
        const point = PADDING + index * spacing;
        ctx.beginPath();
        ctx.moveTo(PADDING, point);
        ctx.lineTo(size - PADDING, point);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(point, PADDING);
        ctx.lineTo(point, size - PADDING);
        ctx.stroke();
      }

      const stars = [[3, 3], [11, 3], [7, 7], [3, 11], [11, 11]];
      ctx.fillStyle = COLOR.star;
      stars.forEach(([x, y]) => {
        ctx.beginPath();
        ctx.arc(PADDING + x * spacing, PADDING + y * spacing, Math.max(2.7, spacing * .1), 0, Math.PI * 2);
        ctx.fill();
      });

      if (this.hover && !this.game.cells[this.hover.y][this.hover.x] && !this.game.winner) {
        const canPlay = this.mode === "local" || this.player === this.game.turn;
        if (canPlay) {
          ctx.globalAlpha = .28;
          this.drawStone(this.hover.x, this.hover.y, this.game.turn, spacing);
          ctx.globalAlpha = 1;
        }
      }

      for (let row = 0; row < SIZE; row += 1) {
        for (let column = 0; column < SIZE; column += 1) {
          const player = this.game.cells[row][column];
          if (player) this.drawStone(column, row, player, spacing);
        }
      }

      if (this.game.lastMove && !this.game.winningLine.length) {
        const { x, y } = this.game.lastMove;
        ctx.strokeStyle = "#b7653c";
        ctx.lineWidth = Math.max(1.5, spacing * .055);
        ctx.beginPath();
        ctx.arc(PADDING + x * spacing, PADDING + y * spacing, spacing * .19, 0, Math.PI * 2);
        ctx.stroke();
      }

      if (this.game.winningLine.length) {
        const start = this.game.winningLine[0];
        const end = this.game.winningLine.at(-1);
        ctx.strokeStyle = "#b7653c";
        ctx.lineWidth = Math.max(2, spacing * .075);
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(PADDING + start.x * spacing, PADDING + start.y * spacing);
        ctx.lineTo(PADDING + end.x * spacing, PADDING + end.y * spacing);
        ctx.stroke();
      }
    }

    drawStone(x, y, player, spacing) {
      const ctx = this.ctx;
      const cx = PADDING + x * spacing;
      const cy = PADDING + y * spacing;
      const radius = spacing * .415;
      ctx.save();
      ctx.shadowColor = "rgba(28, 20, 9, .28)";
      ctx.shadowBlur = radius * .24;
      ctx.shadowOffsetY = radius * .12;
      const gradient = ctx.createRadialGradient(cx - radius * .32, cy - radius * .38, radius * .08, cx, cy, radius);
      if (player === 1) {
        gradient.addColorStop(0, "#59615d");
        gradient.addColorStop(0.24, COLOR.black);
        gradient.addColorStop(1, COLOR.blackRim);
      } else {
        gradient.addColorStop(0, "#ffffff");
        gradient.addColorStop(0.28, COLOR.white);
        gradient.addColorStop(1, COLOR.whiteRim);
      }
      ctx.fillStyle = gradient;
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    render() {
      const moveCount = this.game.moves.length;
      const blackTurn = this.game.turn === 1;
      const winner = this.game.winner;
      const isLastMine = this.mode === "local" || this.game.moves.at(-1)?.player === this.player;
      this.undoButton.disabled = this.mode === "online" ? !this.network?.ready || !isLastMine : !moveCount;
      this.meta.textContent = winner
        ? winner === 3 ? "DRAW · BOARD FULL" : `${winner === 1 ? "BLACK" : "WHITE"} WINS · ${moveCount} / 225`
        : `${blackTurn ? "BLACK" : "WHITE"} TO MOVE · ${moveCount} / 225`;
      this.turnLabel.textContent = winner
        ? winner === 3 ? "本局和棋" : `${winner === 1 ? "黑棋" : "白棋"}获胜`
        : blackTurn ? "黑棋落子" : "白棋落子";
      this.turnDisplay.querySelector(".stone").className = `stone ${blackTurn ? "stone-black" : "stone-white"}`;
      this.statusLight.classList.toggle("is-live", !winner);
      this.canvas.setAttribute("aria-label", winner
        ? winner === 3 ? "五子棋棋盘，本局和棋" : `五子棋棋盘，${winner === 1 ? "黑棋" : "白棋"}获胜` 
        : `五子棋棋盘，第 ${this.focusPoint.y + 1} 行第 ${this.focusPoint.x + 1} 列，${blackTurn ? "黑棋" : "白棋"}落子`);
      this.playerRows.forEach((row, index) => {
        const id = index + 1;
        const active = !winner && this.game.turn === id;
        row.classList.toggle("is-current", active);
        this.playerStates[index].textContent = winner ? winner === id ? "获胜" : winner === 3 ? "和棋" : "结束" : active ? "思考中" : "等待";
      });
      this.paint();
    }

    persist() {
      write(STORAGE_KEYS.gomoku, this.game.toJSON());
    }

    celebrate() {
      const shell = document.querySelector(".gomoku-board-shell");
      shell.classList.remove("is-won");
      void shell.offsetWidth;
      shell.classList.add("is-won");
    }

    say(text) {
      this.message.textContent = text;
      this.onMessage?.(text);
    }
  }

  root.GomokuView = GomokuView;
})(window);





