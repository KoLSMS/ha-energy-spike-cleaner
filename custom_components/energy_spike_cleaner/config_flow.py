"""Config flow and menu-based options flow for Energy Spike & Anomaly Cleaner."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_BACK,
    CONF_BACKUP_RETENTION_COUNT,
    CONF_BACKUP_RETENTION_DAYS,
    CONF_DEFAULT_STRATEGY,
    CONF_DETECT_NEGATIVE_JUMPS,
    CONF_DETECT_ZERO_DROPS,
    CONF_EXCLUDED_STATISTICS,
    CONF_LOOKBACK_DAYS,
    CONF_MAX_DELTA_PER_HOUR,
    CONF_OUTLIER_ENABLED,
    CONF_OUTLIER_FACTOR,
    CONF_OUTLIER_MIN_ABS_DELTA,
    CONF_OVERRIDE_MAX_DELTA,
    CONF_OVERRIDE_STATISTIC_ID,
    CONF_OVERRIDE_TARGET,
    CONF_SENSOR_OVERRIDES,
    CONF_UPDATE_STATE,
    DATA_LAST_SCAN_ANOMALIES,
    DEFAULT_BACKUP_RETENTION_COUNT,
    DEFAULT_BACKUP_RETENTION_DAYS,
    DEFAULT_DETECT_NEGATIVE_JUMPS,
    DEFAULT_DETECT_ZERO_DROPS,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_MAX_DELTA_PER_HOUR,
    DEFAULT_OUTLIER_ENABLED,
    DEFAULT_OUTLIER_FACTOR,
    DEFAULT_OUTLIER_MIN_ABS_DELTA,
    DEFAULT_STRATEGY,
    DEFAULT_UPDATE_STATE,
    DOMAIN,
    NAME,
    REPAIR_STRATEGIES,
    localize_anomaly_type,
)
from .services import async_apply_selected_targets, async_run_dashboard_scan_preview


def _detection_schema(
    defaults: dict[str, Any], *, include_back: bool = False
) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Optional(
            CONF_LOOKBACK_DAYS,
            default=defaults.get(CONF_LOOKBACK_DAYS, DEFAULT_LOOKBACK_DAYS),
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0,
                max=3650,
                step=1,
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
        vol.Optional(
            CONF_DETECT_NEGATIVE_JUMPS,
            default=defaults.get(
                CONF_DETECT_NEGATIVE_JUMPS, DEFAULT_DETECT_NEGATIVE_JUMPS
            ),
        ): selector.BooleanSelector(),
        vol.Optional(
            CONF_DETECT_ZERO_DROPS,
            default=defaults.get(CONF_DETECT_ZERO_DROPS, DEFAULT_DETECT_ZERO_DROPS),
        ): selector.BooleanSelector(),
        vol.Optional(
            CONF_MAX_DELTA_PER_HOUR,
            default=defaults.get(CONF_MAX_DELTA_PER_HOUR, DEFAULT_MAX_DELTA_PER_HOUR),
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0,
                max=1_000_000,
                step=0.1,
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
        vol.Optional(
            CONF_OUTLIER_ENABLED,
            default=defaults.get(CONF_OUTLIER_ENABLED, DEFAULT_OUTLIER_ENABLED),
        ): selector.BooleanSelector(),
        vol.Optional(
            CONF_OUTLIER_FACTOR,
            default=defaults.get(CONF_OUTLIER_FACTOR, DEFAULT_OUTLIER_FACTOR),
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=1.5,
                max=100.0,
                step=0.5,
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
        vol.Optional(
            CONF_OUTLIER_MIN_ABS_DELTA,
            default=defaults.get(
                CONF_OUTLIER_MIN_ABS_DELTA, DEFAULT_OUTLIER_MIN_ABS_DELTA
            ),
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0.0,
                max=1_000_000.0,
                step=0.1,
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
    }
    if include_back:
        fields[vol.Optional(CONF_BACK, default=False)] = selector.BooleanSelector()
    return vol.Schema(fields)


def _repair_schema(
    defaults: dict[str, Any], *, include_back: bool = False
) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Optional(
            CONF_DEFAULT_STRATEGY,
            default=defaults.get(CONF_DEFAULT_STRATEGY, DEFAULT_STRATEGY),
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=list(REPAIR_STRATEGIES),
                translation_key="repair_strategy",
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        ),
        vol.Optional(
            CONF_UPDATE_STATE,
            default=defaults.get(CONF_UPDATE_STATE, DEFAULT_UPDATE_STATE),
        ): selector.BooleanSelector(),
    }
    if include_back:
        fields[vol.Optional(CONF_BACK, default=False)] = selector.BooleanSelector()
    return vol.Schema(fields)


def _backups_schema(
    defaults: dict[str, Any], *, include_back: bool = False
) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Optional(
            CONF_BACKUP_RETENTION_COUNT,
            default=defaults.get(
                CONF_BACKUP_RETENTION_COUNT, DEFAULT_BACKUP_RETENTION_COUNT
            ),
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=1,
                max=500,
                step=1,
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
        vol.Optional(
            CONF_BACKUP_RETENTION_DAYS,
            default=defaults.get(
                CONF_BACKUP_RETENTION_DAYS, DEFAULT_BACKUP_RETENTION_DAYS
            ),
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=1,
                max=3650,
                step=1,
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
    }
    if include_back:
        fields[vol.Optional(CONF_BACK, default=False)] = selector.BooleanSelector()
    return vol.Schema(fields)


def _excluded_schema(
    defaults: dict[str, Any], *, include_back: bool = False
) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Optional(
            CONF_EXCLUDED_STATISTICS,
            default=defaults.get(CONF_EXCLUDED_STATISTICS, []),
        ): selector.EntitySelector(
            selector.EntitySelectorConfig(multiple=True, domain="sensor")
        ),
    }
    if include_back:
        fields[vol.Optional(CONF_BACK, default=False)] = selector.BooleanSelector()
    return vol.Schema(fields)


class EnergySpikeCleanerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the two-step UI configuration flow with Back navigation."""

    VERSION = 1

    def __init__(self) -> None:
        self._draft: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")

        if user_input is not None:
            self._draft.update(user_input)
            return await self.async_step_repair_and_backups()

        return self.async_show_form(
            step_id="user",
            data_schema=_detection_schema(self._draft, include_back=False),
        )

    async def async_step_repair_and_backups(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_user()
            cleaned = {k: v for k, v in user_input.items() if k != CONF_BACK}
            self._draft.update(cleaned)
            self._draft.setdefault(CONF_SENSOR_OVERRIDES, {})
            return self.async_create_entry(title=NAME, data=self._draft)

        fields: dict[Any, Any] = {}
        fields.update(_repair_schema(self._draft).schema)
        fields.update(_backups_schema(self._draft).schema)
        fields.update(_excluded_schema(self._draft).schema)
        fields[vol.Optional(CONF_BACK, default=False)] = selector.BooleanSelector()

        return self.async_show_form(
            step_id="repair_and_backups",
            data_schema=vol.Schema(fields),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return EnergySpikeCleanerOptionsFlow(config_entry)


class EnergySpikeCleanerOptionsFlow(OptionsFlow):
    """Menu-based options flow with Back navigation on every step."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._config_entry = config_entry
        self._draft: dict[str, Any] = {
            **config_entry.data,
            **config_entry.options,
        }
        raw_overrides = self._draft.get(CONF_SENSOR_OVERRIDES)
        self._draft[CONF_SENSOR_OVERRIDES] = (
            dict(raw_overrides) if isinstance(raw_overrides, dict) else {}
        )

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the main options menu."""
        menu_options = [
            "select_anomalies",
            "detection",
            "repair",
            "backups",
            "sensor_overrides",
            "excluded",
            "save",
        ]
        return self.async_show_menu(
            step_id="init",
            menu_options=menu_options,
        )

    async def async_step_select_anomalies(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show detected anomalies as checkboxes and repair only selected items."""
        cached: list[dict[str, Any]] = list(
            self.hass.data.get(DOMAIN, {}).get(DATA_LAST_SCAN_ANOMALIES) or []
        )
        if not cached and user_input is None:
            await async_run_dashboard_scan_preview(self.hass)
            cached = list(
                self.hass.data.get(DOMAIN, {}).get(DATA_LAST_SCAN_ANOMALIES) or []
            )

        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_init()

            selected_keys: list[str] = list(user_input.get("selected_anomalies") or [])
            if not selected_keys:
                return await self.async_step_init()

            targets: list[dict[str, Any]] = []
            for key in selected_keys:
                if "|" not in key:
                    continue
                stat_id, ts_str = key.rsplit("|", 1)
                try:
                    targets.append(
                        {"statistic_id": stat_id, "start_ts": float(ts_str)}
                    )
                except ValueError:
                    continue

            if targets:
                await async_apply_selected_targets(
                    self.hass,
                    targets,
                    strategy=str(
                        user_input.get(
                            CONF_DEFAULT_STRATEGY,
                            self._draft.get(CONF_DEFAULT_STRATEGY, DEFAULT_STRATEGY),
                        )
                    ),
                    update_state=bool(
                        user_input.get(
                            CONF_UPDATE_STATE,
                            self._draft.get(CONF_UPDATE_STATE, DEFAULT_UPDATE_STATE),
                        )
                    ),
                )
            return await self.async_step_init()

        if not cached:
            return self.async_show_form(
                step_id="no_anomalies",
                data_schema=vol.Schema(
                    {vol.Optional(CONF_BACK, default=True): selector.BooleanSelector()}
                ),
            )

        options: list[selector.SelectOptionDict] = []
        is_de = (self.hass.config.language or "").lower().startswith("de")
        for item in cached:
            unit = f" {item['unit_of_measurement']}" if item.get("unit_of_measurement") else ""
            when = str(item.get("local_time") or "")[:16].replace("T", " ")
            type_label = localize_anomaly_type(str(item["anomaly_type"]), is_de=is_de)
            label = (
                f"{when} · {item['statistic_id']} · "
                f"{float(item['delta_sum']):g}{unit} ({type_label})"
            )
            value = f"{item['statistic_id']}|{item['start_ts']}"
            options.append(selector.SelectOptionDict(value=value, label=label))

        schema = vol.Schema(
            {
                vol.Optional("selected_anomalies", default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options,
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
                vol.Optional(
                    CONF_DEFAULT_STRATEGY,
                    default=self._draft.get(CONF_DEFAULT_STRATEGY, DEFAULT_STRATEGY),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(REPAIR_STRATEGIES),
                        translation_key="repair_strategy",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CONF_UPDATE_STATE,
                    default=self._draft.get(CONF_UPDATE_STATE, DEFAULT_UPDATE_STATE),
                ): selector.BooleanSelector(),
                vol.Optional(CONF_BACK, default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="select_anomalies",
            data_schema=schema,
        )

    async def async_step_no_anomalies(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Return to the options menu when no anomalies were found."""
        return await self.async_step_init()

    async def async_step_detection(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if not user_input.get(CONF_BACK):
                self._draft.update(
                    {k: v for k, v in user_input.items() if k != CONF_BACK}
                )
            return await self.async_step_init()
        return self.async_show_form(
            step_id="detection",
            data_schema=_detection_schema(self._draft, include_back=True),
        )

    async def async_step_repair(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if not user_input.get(CONF_BACK):
                self._draft.update(
                    {k: v for k, v in user_input.items() if k != CONF_BACK}
                )
            return await self.async_step_init()
        return self.async_show_form(
            step_id="repair",
            data_schema=_repair_schema(self._draft, include_back=True),
        )

    async def async_step_backups(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if not user_input.get(CONF_BACK):
                self._draft.update(
                    {k: v for k, v in user_input.items() if k != CONF_BACK}
                )
            return await self.async_step_init()
        return self.async_show_form(
            step_id="backups",
            data_schema=_backups_schema(self._draft, include_back=True),
        )

    async def async_step_excluded(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if not user_input.get(CONF_BACK):
                self._draft.update(
                    {k: v for k, v in user_input.items() if k != CONF_BACK}
                )
            return await self.async_step_init()
        return self.async_show_form(
            step_id="excluded",
            data_schema=_excluded_schema(self._draft, include_back=True),
        )

    async def async_step_sensor_overrides(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        overrides: dict[str, float] = self._draft.get(CONF_SENSOR_OVERRIDES, {})
        menu_options = ["add_override"]
        if overrides:
            menu_options.append("remove_override")
        menu_options.append("init")
        return self.async_show_menu(
            step_id="sensor_overrides",
            menu_options=menu_options,
        )

    async def async_step_add_override(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if not user_input.get(CONF_BACK):
                stat_id = str(user_input[CONF_OVERRIDE_STATISTIC_ID]).strip()
                max_delta = float(user_input[CONF_OVERRIDE_MAX_DELTA])
                if stat_id:
                    overrides = dict(self._draft.get(CONF_SENSOR_OVERRIDES, {}))
                    overrides[stat_id] = max_delta
                    self._draft[CONF_SENSOR_OVERRIDES] = overrides
            return await self.async_step_sensor_overrides()

        schema = vol.Schema(
            {
                vol.Required(CONF_OVERRIDE_STATISTIC_ID): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(
                    CONF_OVERRIDE_MAX_DELTA, default=22.0
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0,
                        max=1_000_000,
                        step=0.1,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(CONF_BACK, default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="add_override",
            data_schema=schema,
        )

    async def async_step_remove_override(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        overrides: dict[str, float] = dict(self._draft.get(CONF_SENSOR_OVERRIDES, {}))
        if not overrides:
            return await self.async_step_sensor_overrides()

        if user_input is not None:
            if not user_input.get(CONF_BACK):
                target = str(user_input.get(CONF_OVERRIDE_TARGET, ""))
                overrides.pop(target, None)
                self._draft[CONF_SENSOR_OVERRIDES] = overrides
            return await self.async_step_sensor_overrides()

        options = [
            selector.SelectOptionDict(value=sid, label=f"{sid} ({val:g}/h)")
            for sid, val in sorted(overrides.items())
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_OVERRIDE_TARGET): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_BACK, default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="remove_override",
            data_schema=schema,
        )

    async def async_step_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Persist all menu changes and close the options flow."""
        return self.async_create_entry(title="", data=self._draft)
