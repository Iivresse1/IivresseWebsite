"use strict";

/* Shared browser and Node entry point. */
(function (root, factory) {
  const api = factory();
  if (root) root.Game2048 = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis === "object" ? globalThis : this, function () {
  const SIZE = 4;
  const DIRECTIONS = {
    left: { row: 0, column: -1 },
    right: { row: 0, column: 1 },
    up: { row: -1, column: 0 },
    down: { row: 1, column: 0 },
  };

  class Game2048 {
    constructor({ random = Math.random } = {}) {
      this.random = random;
      this.reset();
    }

    reset() {
      this.cells = Array(16).fill(0);
      this.score = 0;
      this.best = this.readBest();
      this.lastGain = 0;
      this.won = false;
      this.over = false;
      this.continued = false;
      this.lastSpawn = null;
      this.addRandomTile();
      this.addRandomTile();
    }

    load(cells) {
      if (!Array.isArray(cells) || cells.length !== 16) throw new Error("2048 棋盘必须包含 16 个格子");
      this.cells = cells.map((value) => Math.max(0, Number(value) || 0));
      this.lastGain = 0;
      this.over = !this.canMove();
    }

    move(direction) {
      if (!(direction in DIRECTIONS) || this.over) return { moved: false, gained: 0, reached2048: false };
      const { cells, gained, moved } = collapse(this.cells, direction);
      if (!moved) return { moved: false, gained: 0, reached2048: false };

      this.cells = cells;
      this.lastGain = gained;
      this.score += gained;
      this.best = Math.max(this.best, this.score);
      this.writeBest();
      const reached2048 = !this.won && cells.some((value) => value >= 2048);
      if (reached2048) this.won = true;
      this.lastSpawn = this.addRandomTile();
      this.over = !this.canMove();
      return { moved: true, gained, reached2048 };
    }

    continueAfterWin() {
      this.continued = true;
    }

    get moveCount() {
      return this.cells.filter(Boolean).length;
    }

    canMove() {
      if (this.cells.includes(0)) return true;
      for (let row = 0; row < SIZE; row += 1) {
        for (let column = 0; column < SIZE; column += 1) {
          const value = this.cells[row * SIZE + column];
          if (column < SIZE - 1 && value === this.cells[row * SIZE + column + 1]) return true;
          if (row < SIZE - 1 && value === this.cells[(row + 1) * SIZE + column]) return true;
        }
      }
      return false;
    }

    addRandomTile() {
      const empty = [];
      this.cells.forEach((value, index) => {
        if (value === 0) empty.push(index);
      });
      if (!empty.length) return null;
      const index = empty[Math.min(empty.length - 1, Math.floor(this.random() * empty.length))];
      this.cells[index] = this.random() < 0.9 ? 2 : 4;
      return index;
    }

    readBest() {
      try {
        return Number(globalThis.localStorage?.getItem("livresse.leisure.2048.best")) || 0;
      } catch {
        return 0;
      }
    }

    writeBest() {
      try {
        globalThis.localStorage?.setItem("livresse.leisure.2048.best", String(this.best));
      } catch {
        // Storage is optional; gameplay should remain available in private mode.
      }
    }

    loadBest() {
      this.best = Math.max(this.best, this.readBest());
    }

    toJSON() {
      return {
        cells: this.cells.slice(),
        score: this.score,
        best: this.best,
        won: this.won,
        over: this.over,
        continued: this.continued,
        lastSpawn: this.lastSpawn,
        lastGain: this.lastGain,
      };
    }

    static restore(state, { random = Math.random } = {}) {
      if (!state || !Array.isArray(state.cells) || state.cells.length !== 16) throw new Error("2048 局面无效");
      const game = new Game2048({ random });
      game.cells = state.cells.map((value) => Math.max(0, Number(value) || 0));
      game.score = Math.max(0, Number(state.score) || 0);
      game.best = Math.max(game.readBest(), Number(state.best) || 0, game.score);
      game.won = Boolean(state.won);
      game.over = Boolean(state.over);
      game.continued = Boolean(state.continued);
      game.lastSpawn = Number.isInteger(state.lastSpawn) ? state.lastSpawn : null;
      game.lastGain = Math.max(0, Number(state.lastGain) || 0);
      return game;
    }
  }

  function collapse(source, direction) {
    const next = Array(16).fill(0);
    let gained = 0;
    let moved = false;

    for (let line = 0; line < SIZE; line += 1) {
      const values = readLine(source, line, direction).filter(Boolean);
      const merged = [];
      for (let index = 0; index < values.length; index += 1) {
        if (values[index] === values[index + 1]) {
          const value = values[index] * 2;
          merged.push(value);
          gained += value;
          index += 1;
        } else {
          merged.push(values[index]);
        }
      }
      while (merged.length < SIZE) merged.push(0);
      writeLine(next, line, direction, merged);
    }

    for (let index = 0; index < 16; index += 1) {
      if (source[index] !== next[index]) moved = true;
    }
    return { cells: next, gained, moved };
  }

  function readLine(cells, line, direction) {
    const values = [];
    for (let offset = 0; offset < SIZE; offset += 1) {
      const index = lineIndex(line, offset, direction);
      values.push(cells[index]);
    }
    return values;
  }

  function writeLine(cells, line, direction, values) {
    values.forEach((value, offset) => {
      cells[lineIndex(line, offset, direction)] = value;
    });
  }

  function lineIndex(line, offset, direction) {
    if (direction === "left") return line * SIZE + offset;
    if (direction === "right") return line * SIZE + (SIZE - 1 - offset);
    if (direction === "up") return offset * SIZE + line;
    return (SIZE - 1 - offset) * SIZE + line;
  }

  return { Game2048, collapse, SIZE };
});
