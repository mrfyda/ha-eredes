# E-REDES Integration for Home Assistant

[![Validate](https://github.com/mrfyda/ha-eredes/actions/workflows/validate.yml/badge.svg)](https://github.com/mrfyda/ha-eredes/actions/workflows/validate.yml)
[![Tests](https://github.com/mrfyda/ha-eredes/actions/workflows/tests.yml/badge.svg)](https://github.com/mrfyda/ha-eredes/actions/workflows/tests.yml)
[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)

A Home Assistant custom integration to fetch energy consumption data from [E-REDES](https://balcaodigital.e-redes.pt) (Portuguese electricity distribution network operator).

## Features

- Fetches 15-minute interval energy consumption data
- Imports up to 1 year of historical data
- Compatible with Home Assistant's Energy Dashboard
- Fetches on setup, restart, and token renewal; prompts when stored data is over 7 days old
- Multi-language support (English, Portuguese)

## Sensors

The integration creates one device per meter (`E-REDES Meter <CPE suffix>`) with two
entities. Entity IDs are derived from the device name, e.g. for a meter whose CPE ends
in `...MY`:

| Sensor | Example entity ID | Description | Unit |
|--------|-------------------|-------------|------|
| Daily Energy | `sensor.e_redes_meter_my_daily_energy` | Total consumption for the most recent fetched complete day. Because E-REDES publishes data with a ~24h delay, this reflects the previous day as of the last fetch. The `data_date` attribute shows which day the value covers. This entity also carries the imported long-term statistics used by the Energy Dashboard. | kWh |
| Power | `sensor.e_redes_meter_my_power` | Average power over the most recent fetched 15-minute interval (derived from that interval's energy). The `data_date` and `reading_timestamp` attributes show how fresh it is. | W |

## Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Click the three dots menu and select "Custom repositories"
3. Add `https://github.com/mrfyda/ha-eredes` with category "Integration"
4. Click "Install"
5. Restart Home Assistant

### Manual Installation

1. Download the latest release from GitHub
2. Copy `custom_components/eredes` to your Home Assistant `config/custom_components/` directory
3. Restart Home Assistant

## Configuration

This integration requires a session token from the E-REDES portal. Due to CAPTCHA protection on the login page, automatic authentication is not possible.

### Getting Your Token

1. Log into [balcaodigital.e-redes.pt](https://balcaodigital.e-redes.pt) in your browser
2. Open browser developer tools (F12)
3. Go to **Application** > **Cookies** > `https://balcaodigital.e-redes.pt`
4. Copy the value of the `aat` cookie

### Adding the Integration

1. Go to **Settings** > **Devices & Services**
2. Click **Add Integration**
3. Search for "E-REDES"
4. Enter your configuration:
   - **Access Token (aat)**: The value of the `aat` cookie from your browser (the full Cookie header is also accepted)
   - **CPE Code**: Your electricity meter CPE code (e.g., `PT0002000012345678AB`)

### Token Expiration and Refresh

The `aat` access token has a hard expiry of about 91 minutes and cannot be renewed automatically: the E-REDES login is protected by reCAPTCHA. The integration therefore does not poll hourly.

It fetches consumption data when the integration is set up, when Home Assistant restarts, and after a fresh token is entered. Each fetch resumes the historical import from the last imported hour, so days missed while the token was expired are backfilled. Sensors keep their last fetched values and show the date they cover (`data_date` attribute).

Home Assistant prompts you to re-authenticate only when the newest imported reading is more than 7 days old and the token is expired or rejected. To renew the token then:

1. Log into [balcaodigital.e-redes.pt](https://balcaodigital.e-redes.pt)
2. Open browser developer tools (F12)
3. Go to **Application** > **Cookies** > `https://balcaodigital.e-redes.pt`
4. Copy the new `aat` cookie value
5. Enter it in the re-authentication form (or **Reconfigure** on the integration)

## Energy Dashboard Setup

On first setup the integration imports up to a year of historical consumption into a
Home Assistant long-term statistic named **E-REDES Energy (`<CPE suffix>`)**
(id `eredes:energy_<cpe suffix>`). On later restarts it resumes from the last imported
hour rather than re-importing the whole year. Add that statistic to your Energy
Dashboard:

1. Go to **Settings** > **Dashboards** > **Energy**
2. Under "Grid consumption", click **Add consumption**
3. Select **E-REDES Energy (`<CPE suffix>`)**

> The **Daily Energy** sensor is an at-a-glance entity for the most recent fetched
> day; the hourly history that feeds the Energy Dashboard is the `eredes:energy_…`
> statistic above. Each token renewal backfills any missed days.

## Known Limitations

| Limitation | Description |
|------------|-------------|
| Manual token | Due to CAPTCHA, tokens must be obtained manually from browser |
| Token expiry | Token expires after about 91 minutes and cannot be refreshed automatically; renew it when you want updated data. Sensors keep the last values and the integration backfills missed days |
| Data delay | E-REDES publishes consumption with roughly a 24h delay, so sensors reflect the previous day rather than real-time |
| Refresh model | The integration does not poll: data updates on setup, restart, and token renewal, not continuously |
| Resolution | Data is provided in 15-minute intervals only |
| Real-time | For real-time monitoring, use a dedicated energy monitor (e.g., Shelly) |

## Troubleshooting

### Invalid Token Error

If you see a token error:

1. Obtain a fresh token by logging into [balcaodigital.e-redes.pt](https://balcaodigital.e-redes.pt)
2. Copy the new `aat` cookie value
3. Reconfigure or re-authenticate the integration

A successful renewal reloads the entry and backfills any missed consumption data.

### No Data

If sensors show "Unknown" or no data:

1. E-REDES publishes data with a ~24h delay, so the most recent full day may take up to a day to appear
2. Check the integration logs for errors
3. Verify your CPE code is correct

## Development

```bash
# Clone the repository
git clone https://github.com/mrfyda/ha-eredes.git
cd ha-eredes

# Install development dependencies (using uv)
uv venv
source .venv/bin/activate
uv pip install -r requirements_test.txt

# Run tests
pytest tests/ -v

# Run linting
ruff check .
mypy custom_components/eredes --strict
```

## License

MIT License - see [LICENSE](LICENSE) for details.

## Disclaimer

This integration is not affiliated with or endorsed by E-REDES. Use at your own risk.
