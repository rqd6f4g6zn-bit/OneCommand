# Game spec fields

Part of the `spec-analyzer` skill, loaded only when the spec needs it (`skill-catalog.py read spec-analyzer/game --phase N`).

```json
{
  "app_type": "game",
  "project_name": "MyGame",
  "game_type": "3d",
  "genre": "adventure",
  "platform": "desktop",
  "game_engine": "",
  "levels": ["main_menu", "level_1", "level_2", "game_over"],
  "characters": ["player", "enemy_basic", "npc_merchant"],
  "game_features": ["save_system", "leaderboard", "achievements", "multiplayer"],
  "build_targets": ["game"]
}
```

### Field definitions

- `game_type`: `"2d"` or `"3d"`. Infer from the prompt; default to `"2d"` when ambiguous.
- `genre`: one of `platformer` | `fps` | `rpg` | `puzzle` | `racing` | `adventure` | `strategy` | `casual`. Infer from the prompt.
- `platform`: `desktop` | `web` | `mobile` | `all`. Default to `desktop` unless the user specifies otherwise.
- `game_engine`: leave empty — this is filled in by the `game-engine-selector` skill at build time.
- `levels`: derive from the prompt (e.g. "three levels" → `["main_menu","level_1","level_2","level_3","game_over"]`). Always include `main_menu` and `game_over`.
- `characters`: derive from the prompt. Always include `player`. Add enemies, NPCs, or bosses as mentioned.
- `game_features`: pick from `save_system`, `leaderboard`, `achievements`, `multiplayer`, `inventory`, `shop`, `dialogue`, `cutscenes`, `controller_support`, `day_night_cycle`. Infer from context.
- `build_targets`: always `["game"]` for game projects.
