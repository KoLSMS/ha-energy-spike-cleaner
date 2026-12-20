"""Config flow and options flow for Energy Spike & Anomaly Cleaner."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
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
    CONF_UPDATE_STATE,
    DEFAULT_BACKUP_RETENTION_COUNT,
    DEFAULT_BACKUP_RETENTION_DAYS,
    DEFAULT_DETECT_NEGATIVE_JUMPS,
    DEFAULT_DETECT_ZERO_DROPS,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_MAX_DELTA_PER_HOUR,
    DEFAULT_OUTLIER_ENABLED,
    DEFAULT_OUTLIER_FACTOR,
    DEFAULT_STRATEGY,
    DEFAULT_UPDATE_STATE,
    DOMAIN,
    NAME,
    REPAIR_STRATEGIES,
)


def _build_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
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
                default=defaults.get(
                    CONF_MAX_DELTA_PER_HOUR, DEFAULT_MAX_DELTA_PER_HOUR
                ),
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
                CONF_UPDATE_STATE,
                default=defaults.get(CONF_UPDATE_STATE, DEFAULT_UPDATE_STATE),
            ): selector.BooleanSelector(),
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
            vol.Optional(
                CONF_EXCLUDED_STATISTICS,
                default=defaults.get(CONF_EXCLUDED_STATISTICS, []),
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(multiple=True, domain="sensor")
            ),
        }
    )


class EnergySpikeCleanerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the initial UI configuration flow."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")

        if user_input is not None:
            return self.async_create_entry(title=NAME, data=user_input)

        return self.async_show_form(
            step_id="user",
            data_schema=_build_schema({}),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return EnergySpikeCleanerOptionsFlow(config_entry)


class EnergySpikeCleanerOptionsFlow(OptionsFlow):
    """Handle option updates for Energy Spike & Anomaly Cleaner."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current: dict[str, Any] = {
            **self._config_entry.data,
            **self._config_entry.options,
        }
        return self.async_show_form(
            step_id="init",
            data_schema=_build_schema(current),
        )
