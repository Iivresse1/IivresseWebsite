"use strict";

(function (root) {
  const { Game2048 } = root.Game2048;
  const { read, write, STORAGE_KEYS } = root.GameStorage;
  const TILE_NAMES = ["", "2", "4", "8", "16", "32", "64", "128", "256", "512", "1024", "2048", "4096", "8192"];

  class Game2048View {
    constructor({ onMessage }) {
      this.board = document.querySelector("[data-number-board]");
      this.score = document.querySelector("[data-score]");
      this.best = document.querySelector("[data-best]");
      this.step = document.querySelector("[data-number-step]");
      this.undoButton = document.querySelector("[data-number-undo]");
      this.resetButton = document.querySelector("[data-number-reset]");
      this.overlay = document.querySelector("[data-number-overlay]");
      this.overlayTitle = document.querySelector("[data-number-overlay-title]");
      this.overlayCopy = document.querySelector("[data-number-overlay-copy]");
      this.overlayAction = document.querySelector("[data-number-overlay-action]");
      this.message = document.querySelector("[data-number-message]");
      this.onMessage = onMessage;
      this.steps = 0;
      this.history = [];
      this.game = this.loadGame();
      this.tiles = [];
      this.bind();
      this.render();
    }

    loadGame() {
      const saved = read(STORAGE_KEYS["2048"]);
      if (!saved) return new Game2048();
      try {
        const game = Game2048.restore(saved);
        this.steps = Number(saved.steps) || 0;
        this.history = Array.isArray(saved.history) ? saved.history : [];
        return game;
      } catch {
        return new Game2048();
      }
    }

    bind() {
      this.board.addEventListener("pointerdown", (event) => {
        this.pointerStart = { x: event.clientX, y: event.clientY };
      });
      this.board.addEventListener("pointerup", (event) => {
        if (!this.pointerStart) return;
        const dx = event.clientX - this.pointerStart.x;
        const dy = event.clientY - this.pointerStart.y;
        this.pointerStart = null;
        if (Math.max(Math.abs(dx), Math.abs(dy)) < 28) return;
        this.move(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "right" : "left") : (dy > 0 ? "down" : "up"));
      });
      window.addEventListener("keydown", (event) => {
        if (document.querySelector('[data-view="2048"]').hidden) return;
        if (event.target.matches("input, textarea, button, select, summary")) return;
        const directions = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", w: "up", s: "down", a: "left", d: "right" };
        const direction = directions[event.key] || directions[event.key.toLowerCase?.()];
        if (!direction) return;
        event.preventDefault();
        this.move(direction);
      });
      this.resetButton.addEventListener("click", () => this.requestReset());
      this.undoButton.addEventListener("click", () => this.undo());
      this.overlayAction.addEventListener("click", () => {
        if (this.game.won && !this.game.continued) {
          this.game.continueAfterWin();
          this.game.over = !this.game.canMove();
          this.render();
        } else if (this.game.over) {
          this.requestReset();
        }
      });
    }

    move(direction) {
      if (this.game.won && !this.game.continued) return;
      const snapshot = this.snapshot();
      const result = this.game.move(direction);
      if (!result.moved) {
        this.shake();
        return;
      }
      this.history.push(snapshot);
      if (this.history.length > 20) this.history.shift();
      this.steps += 1;
      this.persist();
      this.render(result.reached2048 ? "达成 2048，继续冲击更高分" : "");
      this.animateMerge(result.gained);
    }

    undo() {
      const previous = this.history.pop();
      if (!previous) return;
      const best = this.game.best;
      this.game = Game2048.restore(previous, { random: Math.random });
      this.game.best = Math.max(best, this.game.best);
      this.game.writeBest();
      this.game.loadBest();
      this.steps = previous.steps;
      this.persist();
      this.render("已回到上一步");
    }

    requestReset() {
      if (this.steps === 0 && !this.game.over) return this.reset();
      root.GameConfirm.open({
        title: "重开 2048？",
        copy: "当前分数和棋盘会被清空，但最高分会保留。",
        onConfirm: () => this.reset(),
      });
    }

    reset() {
      this.game = new Game2048();
      this.steps = 0;
      this.history = [];
      this.persist();
      this.render("新的棋盘，祝你好运");
    }

    snapshot() {
      return { ...this.game.toJSON(), steps: this.steps };
    }

    persist() {
      write(STORAGE_KEYS["2048"], this.snapshot());
    }

    render(message = "") {
      this.board.innerHTML = "";
      this.tiles = this.game.cells.map((value, index) => {
        const tile = document.createElement("div");
        tile.className = `number-tile${value ? ` tile-${Math.min(value, 8192)}` : " is-empty"}`;
        tile.dataset.index = String(index);
        tile.setAttribute("role", "gridcell");
        tile.setAttribute("aria-label", value ? `${value}` : "空格");
        tile.textContent = value ? String(value) : "";
        if (index === this.game.lastSpawn) tile.classList.add("is-new");
        this.board.append(tile);
        return tile;
      });
      this.score.textContent = String(this.game.score);
      this.best.textContent = String(this.game.best);
      this.step.textContent = `${String(this.steps).padStart(2, "0")} / 步`;
      this.undoButton.disabled = this.history.length === 0;
      this.renderOverlay();
      if (message) this.say(message);
    }

    renderOverlay() {
      const reachedGoal = this.game.won && !this.game.continued;
      if (!reachedGoal && !this.game.over) {
        this.overlay.hidden = true;
        return;
      }
      this.overlay.hidden = false;
      this.overlay.classList.toggle("is-over", this.game.over);
      if (reachedGoal) {
        this.overlayTitle.textContent = "2048";
        this.overlayCopy.textContent = "你做到了。还可以继续合并，挑战更高分。";
        this.overlayAction.textContent = "继续游戏";
      } else {
        this.overlayTitle.textContent = "棋盘已满";
        this.overlayCopy.textContent = "没有可合并的方块了。换个方向或重新开始。";
        this.overlayAction.textContent = "再来一局";
      }
    }

    animateMerge(gained) {
      if (!gained) return;
      const active = this.tiles.filter((tile) => !tile.classList.contains("is-empty"));
      active.at(-1)?.classList.add("is-merged");
      this.say(`合并 +${gained}`);
    }

    shake() {
      this.board.classList.remove("is-shaking");
      void this.board.offsetWidth;
      this.board.classList.add("is-shaking");
    }

    say(text) {
      this.message.textContent = text;
      this.onMessage?.(text);
    }
  }

  root.Game2048View = Game2048View;
})(window);
