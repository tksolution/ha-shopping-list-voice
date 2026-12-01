# Shopping List – Voice Input for Home Assistant

Brings the synced lists of the app **Shopping List – Voice Input** (Android, and the web app at
[shopping-app.net/lists](https://shopping-app.net/lists/)) into Home Assistant as to-do lists.

- Every synced list becomes a to-do list (`todo.<list name>`), new and deleted lists appear and disappear on their own
- Add, cross off, rename and delete items, "remove completed", in the to-do dashboard card or via services
- Changes arrive in real time in both directions (push, no polling)
- Works with **Assist**: *"Add milk to my Groceries list"* puts milk on the list `Groceries`
- The state of a list is the number of open items, handy for automations

> Status: early test version (0.1). Please report problems as a
> [GitHub issue](https://github.com/tksolution/ha-shopping-list-voice/issues).

## Requirements

- A **sync account** of the app. In the Android app: ⋮ → *Synchronization* → create an account, then share the
  lists you want. Only shared (synced) lists are visible to Home Assistant.
- The iPhone app uses a separate sync and is not supported.
- Home Assistant 2025.1 or newer.

## Installation

### HACS

1. HACS → three dots → *Custom repositories* → add `https://github.com/tksolution/ha-shopping-list-voice`, type *Integration*
2. Search for "Shopping List – Voice Input", install, restart Home Assistant

### Manually

Copy `custom_components/shopping_list_voice` into the `custom_components` folder of your Home Assistant
configuration and restart.

## Set-up

Settings → Devices & services → *Add integration* → "Shopping List – Voice Input", then sign in with the
e-mail address and password of your sync account. The password is used only once; Home Assistant keeps a
login token, not the password. If you change the password later, Home Assistant asks you to sign in again.

### Options

| Option | Default | Meaning |
|---|---|---|
| Count up items that are already on the list | on | Same as in the app: adding "Milk" while milk is open on the list raises its quantity (2, 3 …). A crossed-off item is always made active again instead of being added twice. |

## How lists look in Home Assistant

| In the app | In Home Assistant |
|---|---|
| Item | To-do item |
| Crossed off | Completed |
| Quantity, unit, price, category | Shown as description, e.g. `2 kg · 1,99 € · Fruit` (read-only, change them in the app) |
| Category headers | Not shown as items (Home Assistant has no groups) |
| New item from Home Assistant | Added at the top of the list, without category (like the web app) |

Not available in Home Assistant: "My items", recipes, offers and lists that are not synced, because they
are stored on the phone only.

## Examples

Add something from an automation:

```yaml
action: todo.add_item
target:
  entity_id: todo.groceries
data:
  item: Coffee
```

Reminder when you arrive at the supermarket and something is still on the list:

```yaml
triggers:
  - trigger: zone
    entity_id: person.me
    zone: zone.supermarket
    event: enter
conditions:
  - condition: numeric_state
    entity_id: todo.groceries
    above: 0
actions:
  - action: notify.mobile_app_my_phone
    data:
      message: "{{ states('todo.groceries') }} items on your shopping list"
```

## Privacy and how it works

Home Assistant talks directly to the app's sync database (Google Firebase) with your own login, exactly like
the web app. There is no server of ours in between and nothing is shared with third parties. Only the data of
your own account is read and written.

Changes are written conflict-free: every command is applied to the current state of the list and only saved
if nobody changed the list in the meantime; otherwise it is applied again on top of the newer state. Phones
with app version 6.0 or newer merge changes from Home Assistant like those of another phone. Older app
versions (5.9.06 and earlier) always save whole lists and can, if they save at the very same moment,
overwrite a change from Home Assistant.

## Development

```bash
python3 -m unittest discover -s tests/unit          # pure logic, no Home Assistant needed
pip install -r requirements_test.txt && pytest       # Home Assistant tests (Python 3.13+)
SYNC_EMAIL=... SYNC_PASSWORD=... python3 tests/live/live_check.py   # against a TEST account only
```

---

## Deutsch (kurz)

Bringt die synchronisierten Listen der App **Einkaufszettel mit Spracheingabe** als To-do-Listen in Home
Assistant: anzeigen, hinzufügen, abhaken, umbenennen, löschen, in Echtzeit in beide Richtungen, auch per
Sprachassistent Assist. Einrichtung über *Einstellungen → Geräte & Dienste → Integration hinzufügen* mit der
E-Mail-Adresse und dem Passwort deines Sync-Kontos (das Passwort wird nicht gespeichert). Sichtbar sind die
Listen, die du in der Android-App unter ⋮ → *Synchronisation* freigegeben hast; die iPhone-App wird nicht
unterstützt. Fragen an support@shopping-app.net.

## License

MIT, see [LICENSE](LICENSE).
