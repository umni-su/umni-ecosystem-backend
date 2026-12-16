## This is a plugin template

### Localization (l10n)

```bash

#1) Move to l10n plugin directory
cd plugins/custom/{plugin_name}/l10n

#2) Sure that plugins/custom/{plugin_name}/l10n/templates directory exists
pybabel extract -o ./templates/messages.pot ../

#3) Add your langs 
pybabel init -i ./templates/messages.pot -d l10n -l en

# 4) Compile
pybabel init -i ./templates/messages.pot -d l10n -l en
```

#### Update translations

```bash

#1) Move to l10n plugin directory
cd plugins/custom/{plugin_name}/l10n

pybabel extract -i ./templates/messages.pot ../

#2) Update
pybabel update -i ./templates/messages.pot -d .

#3) Compile
pybabel compile -d . -D messages
```

### Dashboard widgets

A plugin can expose widgets to the dashboard constructor by overriding
`get_widget_providers()`. The registry automatically namespaces provider types
as `plugin.<plugin_name>.<provider.type>` and unregisters them on plugin stop.

```python
from pydantic import Field
from plugins.base_plugin import BasePlugin, BasePluginConfig
from classes.widgets.base import WidgetContext, WidgetOptions, WidgetProvider


class StatusOptions(WidgetOptions):
    name: str = Field(default='Status', description='Display name')


class MyStatusProvider(WidgetProvider):
    type = 'status'
    title = 'My plugin status'
    description = 'Current state from my plugin'
    category = 'plugins'
    render = 'stat'  # stat, gauge, series, table, feed, image
    icon = 'mdi-puzzle-outline'
    options_model = StatusOptions
    refresh_ms = 10000

    @classmethod
    def fetch(cls, options: StatusOptions, ctx: WidgetContext) -> dict:
        return {'value': 'online', 'subtitle': options.name}


class MyPlugin(BasePlugin):
    # ...
    def get_widget_providers(self):
        return [MyStatusProvider]
```

Widget instances store only `type`, `title`, `options` and grid coordinates in
the database; plugin reloads do not delete existing widgets, they just become
`unavailable` while the plugin is stopped.