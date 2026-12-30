# Reader controls

The reader controls provide three compact groups: page theme, typeface, and text size. Focus mode remains in the Page group. Theme previews and font choices use a single horizontal row with touch scrolling; text size uses one discrete slider. Standard users can preview Pro choices and are sent to `/pro` when they select one.

## Behavior

- Linen, Ink, and Twilight themes are available to everyone. Aurora, Ember, Camellia, and Midnight are Pro themes.
- Serif and the default 100% size are available to everyone. Sans-serif and the remaining text sizes require Pro.
- Focus mode hides the chapter list and requires Pro.
- Reading width and line-spacing controls are not part of the reader controls.
- The website clones its panel markup on the first Aa click and imports its interaction module on demand. Flutter opens the settings sheet on Aa and checks Pro access only when required.
- Preferences are local to the browser or device and do not sync between devices.

## Access and state flow

```mermaid
sequenceDiagram
    participant Reader as Web or Flutter reader
    participant API as Flask capability route
    participant Pro as ProService
    participant Local as Browser storage or Flutter SQLite
    Reader->>Reader: Open Aa controls on demand
    Reader->>API: GET /api/pro/capabilities (Flutter when needed)
    API->>Pro: has_feature(username, reader_focus_tools)
    Pro-->>API: Boolean access
    API-->>Reader: features.reader_focus_tools
    Reader->>Local: Read and save local appearance preferences
```

The website resolves the same feature in `read_book` and passes the effective entitlement to the reader template. The feature code remains `ProService.READER_FOCUS_TOOLS`; `ProService.has_feature()` grants it to Pro users and users with the direct feature entitlement.

## Preference keys

| Setting | Stored key | Allowed values | Default |
|---|---|---|---|
| Focus mode | `nebab_reader_focus_mode` | `off`, `on` | `off` |
| Typeface | `nebab_reader_font_family` | `serif`, `sans` | `serif` |
| Text size | `nebab_reader_font_size` | `0.98rem`, `1.06rem`, `1.14rem`, `1.24rem`, `1.36rem` | `1.14rem` |

The website stores these in browser `localStorage`; Flutter stores them in its existing `app_settings` table. They are per browser or device, not per account. The reader validates values before applying them. Older width and line-spacing entries may remain in local storage or SQLite, but the reader no longer reads or writes them.

## API and offline behavior

`GET /api/pro/capabilities` returns:

```json
{
  "features": {
    "reader_focus_tools": true
  }
}
```

Flutter requires a signed-in session to check access. Local preference data does not grant Pro access. The endpoint does not store preferences.

## Code ownership

- `app/pro/service.py` defines the feature key and resolves access.
- `app/web/pro.py` exposes the authenticated capability response.
- `app/web/reader.py` provides the website template with its verified capability.
- `app/templates/index.html` mounts the popover shell; `app/templates/reader/_appearance_controls.html` owns the page, font, and size panels.
- `app/static/js/reader-appearance.js` owns lazy mounting, panel navigation, local preferences, and Pro-option routing. `app/static/js/main.js` loads it from the Aa action.
- `app/static/js/theme.js` owns theme loading and rejects non-Pro theme activation.
- `app/static/css/reading-room.css` owns the responsive panel and reader settings.
- `flutterApp/lib/core/pro/pro_feature_repository.dart` reads the capability response.
- `flutterApp/lib/features/reader/reader_controls_sheet.dart` owns the Flutter panels and previews.
- `flutterApp/lib/features/reader/reader_screen.dart` owns reader state, entitlement checks, and local persistence.

Keep Pro checks on `ProService`; client visibility does not replace server-side checks for future protected operations.
