"use strict";

/* Shared browser and Node entry point. */
(function (root, factory) {
  const api = factory();
  if (root) root.GomokuGame = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis === "object" ? globalThis : this, function () {
  const SIZE = 15;
  const DIRECTIONS = [
    [1, 0],
    [0, 1],
    [1, 1],
    [1, -1],
  ];

  class GomokuGame {
    constructor() {
      this.reset();
    }

    reset() {
      this.cells = emptyBoard();
      this.turn = 1;
      this.winner = 0;
      this.winningLine = [];
      this.moves = [];
      this.lastMove = null;
    }

    play(x, y) {
      if (!Number.isInteger(x) || !Number.isInteger(y) || x < 0 || x >= SIZE || y < 0 || y >= SIZE) {
        return { ok: false, reason: "out-of-bounds" };
      }
      if (this.winner) return { ok: false, reason: "finished" };
      if (this.cells[y][x]) return { ok: false, reason: "occupied" };

      const player = this.turn;
      this.cells[y][x] = player;
      const move = { x, y, player };
      this.moves.push(move);
      this.lastMove = move;
      const line = findLine(this.cells, x, y, player);
      if (line.length >= 5) {
        this.winner = player;
        this.winningLine = line.slice(0, 5);
      } else if (this.moves.length === SIZE * SIZE) {
        this.winner = 3;
      } else {
        this.turn = player === 1 ? 2 : 1;
      }
      return { ok: true, move, winner: this.winner };
    }

    undo() {
      const move = this.moves.pop();
      if (!move) return null;
      this.cells[move.y][move.x] = 0;
      this.turn = move.player;
      this.winner = 0;
      this.winningLine = [];
      this.lastMove = this.moves.at(-1) || null;
      return move;
    }

    toJSON() {
      return {
        cells: this.cells.map((row) => row.slice()),
        turn: this.turn,
        winner: this.winner,
        winningLine: this.winningLine.map((point) => ({ ...point })),
        moves: this.moves.map((move) => ({ ...move })),
        lastMove: this.lastMove ? { ...this.lastMove } : null,
      };
    }

    static restore(state) {
      if (!state || !Array.isArray(state.cells) || state.cells.length !== SIZE) throw new Error("五子棋局面无效");
      const game = new GomokuGame();
      game.cells = state.cells.map((row) => {
        if (!Array.isArray(row) || row.length !== SIZE) throw new Error("五子棋棋盘尺寸无效");
        return row.map((value) => [0, 1, 2].includes(value) ? value : 0);
      });
      game.turn = state.turn === 2 ? 2 : 1;
      game.winner = [0, 1, 2, 3].includes(state.winner) ? state.winner : 0;
      game.winningLine = Array.isArray(state.winningLine) ? state.winningLine : [];
      game.moves = Array.isArray(state.moves) ? state.moves : [];
      game.lastMove = state.lastMove || game.moves.at(-1) || null;
      return game;
    }
  }

  function emptyBoard() {
    return Array.from({ length: SIZE }, () => Array(SIZE).fill(0));
  }

  function findLine(cells, x, y, player) {
    let best = [];
    DIRECTIONS.forEach(([dx, dy]) => {
      const line = [{ x, y, player }];
      for (const sign of [-1, 1]) {
        let nextX = x + dx * sign;
        let nextY = y + dy * sign;
        while (isPlayer(cells, nextX, nextY, player)) {
          const point = { x: nextX, y: nextY, player };
          if (sign < 0) line.unshift(point);
          else line.push(point);
          nextX += dx * sign;
          nextY += dy * sign;
        }
      }
      if (line.length > best.length) best = line;
    });
    return best;
  }

  function isPlayer(cells, x, y, player) {
    return y >= 0 && y < SIZE && x >= 0 && x < SIZE && cells[y][x] === player;
  }

  return { GomokuGame, findLine, emptyBoard, SIZE };
});
