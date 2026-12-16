# stackslib

A simple Python implementation of the UNO card game.

## Installation

```bash
git clone https://github.com/workonfire/stackslib.git
cd stackslib
meson setup build
meson compile -C build
meson install -C build
```

Run the test suite with:

```bash
meson test -C build
```

## Multiplayer server

Start a local multiplayer server:

```bash
stackslib-server
```

Server options:

```bash
stackslib-server --host 127.0.0.1 --port 8765 --rules '{"starting_cards": 7, "card_stacking": true}'
```

You can pass `--rules` either as an inline JSON object or as a path to a JSON file:

```bash
stackslib-server --rules ./rules.json
```

Rules passed via `--rules` configure the **default rules** for newly created rooms. Each room maintains its own independent ruleset and can customize them without affecting other rooms:

- Set custom rules when creating a room: `{"action": "join", "room": "custom", "name": "alice", "rules": {"starting_cards": 5, "allow_pass": false}}`
- Update a room's rules in the lobby: `{"action": "set_rules", "rules": {"draw_card_queuing": true}}` (accepts a JSON object or JSON object string)
- Reset a room's rules back to the server defaults: `{"action": "reset_rules"}`

### Computer players in multiplayer

Any number of computer players can be added to a room in the lobby using WebSocket actions:

- Add one computer (auto-named `computer1`, `computer2`, ..., default difficulty `medium`): `{"action": "add_computer"}`
- Add a computer with a specific AI difficulty (`easy`, `medium`, or `hard`): `{"action": "add_computer", "difficulty": "hard"}`
- Add multiple computers at once: `{"action": "add_computer", "count": 3, "difficulty": "medium"}`
- Add a named computer: `{"action": "add_computer", "name": "bot_anna", "difficulty": "hard"}`
- Remove the last computer (or a specific one): `{"action": "remove_computer"}` / `{"action": "remove_computer", "name": "computer1"}`

Computer players automatically take their turns during the game according to all active room rules and only read public game state (never peeking at other players' hands):

- `easy`: random legal move selection.
- `medium` (default): rule-aware tactical heuristic (auto-stacking optimization, extra-turn winning chains, threat response, queuing defense, wildcard conservation, and opponent color tracking).
- `hard`: opponent belief tracking combined with determinized Monte Carlo rollouts.

You can benchmark the AI difficulties locally with:

```bash
python scripts/benchmark_ai.py --games 200
```

### Custom rules

| Rule | Type | Default | Description |
| --- | --- | --- | --- |
| `starting_cards` | `int` (`>= 2`) | `7` | Number of cards dealt to each player at the start of a game. |
| `card_stacking` | `bool` | `true` | Automatically stack cards of the same type from your hand in one turn (excluding wild and draw cards). |
| `draw_card_stacking` | `bool` | `false` | Automatically stack `+2` cards with `+2` cards and `+4` cards with `+4` cards from your hand in one turn. |
| `draw_card_queuing` | `bool` | `false` | Queue `+2` onto `+2` and `+4` onto `+4` across consecutive players, accumulating the draw penalty until a player draws it. |
| `draw_until_playable` | `bool` | `true` | Allow drawing one card at a time until a playable card is obtained. When `false`, at most one card can be drawn per turn (auto-advancing if still unplayable). |
| `allow_pass` | `bool` | `true` | Allow players to pass their turn (blocked while a queued draw penalty is active). |
| `keep_turn_after_draw_penalty` | `bool` | `false` | Allow a player to keep their turn and continue playing after being forced to draw `+2` or `+4` penalty cards. |
| `skip_card_queuing` | `bool` | `false` | Queue `Skip` cards across consecutive players so the target player can counter with their own `Skip` card or pass to accept the skip penalty. |
| `skip_multiple_turns` | `bool` | `false` | Block the targeted player for `N` turns when `N` `Skip` cards are stacked/queued together. Mutually exclusive with `skip_multiple_players`. |
| `skip_multiple_players` | `bool` | `false` | Skip `N` consecutive players around the table (wrapping around, including the player who played the cards) for 1 turn each when `N` `Skip` cards are stacked/queued together. Mutually exclusive with `skip_multiple_turns`. |

## API Preview
These are just **examples**.
- Inspecting a card
```python
card = Card(CardType.CARD_6, CardColor.BLUE)
other_card = Card.from_str('7 RED')
if card.playable(other_card):
    print("This card is playable with the other card.")
```

- Generating a deck
```python
deck = Deck()
cards: list[Card] = deck.draw(15)
```

- Inspecting a player
```python
player = Player('wzium')
bot = Player('Computer', is_computer=True, ai_difficulty='hard')
if player.is_computer:
    print("The player is a computer.")
if len(player.hand) == 0:
    print("The player does not have any card.")
```

- Working with the table
```python
players: list[Player] = [Player('Wzium'), Player('Computer')]
rules: dict[str, Any] = {
    'starting_cards': 7,
    'card_stacking': True,
    'draw_card_stacking': True,
    'draw_card_queuing': True,
    'draw_until_playable': True,
    'allow_pass': True,
    'keep_turn_after_draw_penalty': True,
    'skip_card_queuing': True,
    'skip_multiple_turns': True,
    'skip_multiple_players': False,
}

table = Table(players, rules)
table.play(table.turn.hand[0], table.turn) # Gets the user to play the first card
print(table.last_played_card) # Get the last played card
table.deal_card(table.next_turn, 5) # Gives 5 cards to the player in next turn
```

- Operating on the game
```python
game = Game(players, rules)
while game.active:
    if game.get_winner() is not None:
        game.win(game.get_winner())
```

- Handling a turn
```python
turn = Turn(table)
print(turn.playable_cards) # gets all currently playable cards
print(turn.most_reasonable_color) # selects the appropriate color based on how many times it appears
print(turn.get_result()) # Prints a card to play with
```
