# Update to 3.1: doorbells and outdoor units

This guide is for Classe 300X and Classe 100X users moving from 3.0.x to
3.1. If you are updating from 3.1.0b1, check the camera locations and
action targets in steps 1 and 2. You do not need to repeat other migration
steps you already completed.

1. In Home Assistant, open **Settings > Repairs** and run the device agent
   update. Then open your BTicino station and its default outdoor unit.
   Find **Doorbell camera** on the indoor station. The **Doorbell ring
   event** and **Door unlock** button are on the default outdoor unit.
   **These three entities keep their IDs and history.** A card that uses
   the existing camera entity ID does not need a new one.
2. Check automations and blueprints that use a BTicino device, ring trigger
   or action. If an action should target one entrance, select that outdoor
   unit, not the station's **Doorbell camera**. Reselect the unit's ring
   event where needed. Use the mappings below if you used a removed action,
   event or attribute.
3. Test the automations you changed, including which entrance the door action
   opens. Then ignore the migration notice in **Repairs**.
4. Before setting up dashboard cards, ring once at each outdoor entrance.
   A unit missing from the station's configuration may appear only after
   its first ring. Check the integration's device list, then use the card
   setup Repair to add the station card and any additional entrance cards.
   If another entrance is detected later, the Repair is offered again.
   Nothing is added to the dashboard without your confirmation.

**Which camera should I choose?** Keep the indoor station's **Doorbell
camera** for calls: it follows the entrance that rings and shows the default
entrance when you start video without a ring. For a view that stays at one
entrance, choose **Camera** on that outdoor unit. When the station supports
entrance-specific video, this includes the default unit even if it is the
only one. The two entities can show the same physical camera; they do not
provide two simultaneous streams.

The separate **Last Visitor** image entity is no longer created. To see a
saved still for an entrance, use that entrance's **Camera** entity or card.
The preview stays blank until there is a still verified for that camera.

## Triggers and blueprints

| Before | In 3.1 |
| --- | --- |
| **Doorbell state** sensor | Use the outdoor unit's **Call** sensor. |
| **Device event** entity | Use the unit's **Door** event, the station's **Stair light** event, or the Home Assistant bus event `bticino_c300x_agent_event_received`. |
| `bticino_c300x_action_received` | This bus event is gone. Observe the entity that was switched or use the **Door** and **Stair light** events. |
| Ring blueprint's **Doorbell** input | Reselect the outdoor unit's **Doorbell ring event**. Use the station's **Station ring** if it should trigger immediately for any entrance. |
| **BTicino Calendar display reminder** | Select the **Door station** device instead of an entry ID. |
| **BTicino strict phrase decision** | Select the **Door** device (station or outdoor unit) instead of an entry ID. The `lock_id` input is gone. |

If you edited your own copies of the blueprints, reimport the updated versions
and reapply your changes as needed.

**Custom event automations:** A trigger for `bticino_c300x_agent_event_received`
that filters on `event_key` will no longer fire. Replace
`event_key: doorbell_pressed` with `event_type: doorbell_pressed`:

```yaml
triggers:
  - trigger: event
    event_type: bticino_c300x_agent_event_received
    event_data:
      event_type: doorbell_pressed
```

In the bus event payload, the top-level `address` moved to `data.address`.
The fields `event`, `event_key`, `event_type_key`, `event_name`,
`event_value`, `event_label` and `event_label_*` were removed.
Use the stable `event_type` key (for example `ringer_muted`), not a
translated label. See the [current event fields](reference.md#events).

The outdoor unit's **Doorbell ring event** fires when the station identifies
the caller, up to 1 s after the ring. Use **Station ring** for the earliest
trigger. The unit event no longer carries `event_key`, `event`,
`video_available` or the other station event fields (for example `entry_id`,
`event_at` and `event_label_*`). It carries `call_id`, `unit`,
`unit_name` and `attribution`; `last_ring_at` and `camera_entity_id` stay.

## Actions

When an integration action used `entry_id`, put the station or outdoor unit
in the Home Assistant action's **Target** instead. For actions replaced by a
button, use `button.press` and select the button itself.

| Before | In 3.1 |
| --- | --- |
| `answer_doorbell_call`, `hangup_doorbell_call` | `answer_call`, `hangup_call`. |
| `evaluate_ring_analysis` with `lock_id` | Remove `lock_id`. If asked to unlock on a match, this action opens the door of the unit that rang. |
| `unlock_door` | The outdoor unit's **Door unlock** button. In templates, replace its `lock_id` attribute with `lock_address` (the bus address, e.g. `20`); use `lock_name` for the label. |
| `stair_light` | The station's **Stair light** button. For a stair light at a separate address, add a **Stair light** activation and use its button. |
| `run_device_activation` | The activation's button. |
| `stop_doorbell_video`, `reboot`, `reload_gui` | **Stop doorbell video**, **Reboot**, **Reload device display** buttons, where available. |
| `delete_latest_video_message`, `delete_latest_text_memo`, `delete_latest_voice_memo` | The corresponding **Delete latest …** buttons, where available. |
| Notify with `mode` | Remove `mode`. In the notification's `data`, use `display: true` for `display`, `tts: true` for `speech`, both switches for `both`, or `led: true` for `led` on a station with a supported message LED. |

See the [current actions](reference.md#actions) and
[notification fields](reference.md#notify-fields).

## Locks, actuators and stair lights

- **Light activations were removed**, not converted to **Actuator**
  activations. The integration reads the station's actuators and stair light
  from the station itself. The activation buttons' `source` attribute shows
  whether the activation comes from `config` or the `station`.
- **Automatic** stair light now switches at the station's own address
  instead of address `10`. **Manual (P and N)** still uses the chosen
  address. Use the station's **Stair light** button in place of the old
  extra button for the manual activation.
- A lock activation at the same lock address as an outdoor unit now appears
  as that unit's **Door unlock** button and keeps the activation's name.
  Update automations that used the old activation button. You can then
  delete the old lock and manual stair light buttons that Home Assistant
  lists as no longer provided.
