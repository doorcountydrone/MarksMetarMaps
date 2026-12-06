import network
import socket
import utime as time
import json
import machine
import neopixel
import gc
import os

try:
    import urequests as requests
except ImportError:
    import requests

try:
    import ujson as json
except ImportError:
    import json

# Configuration
AP_SSID = 'MetarMap-Setup'
# Matches main.py BOARD_ID for /status while in setup AP mode.
BOARD_ID = "pico"
AP_PASSWORD = 'metar123'
CONFIG_FILE = 'wifi_config.json'
# Same file name as main.py uses for airport codes
AIRPORT_FILE = 'airports4.txt'
# If STA credentials exist and nobody is using setup AP, reboot after this idle time
# so a late-coming router (power fail) can be joined on the next boot.
AP_IDLE_REBOOT_S = 480  # 8 minutes
AP_ACCEPT_TIMEOUT_S = 1.0

# LED configuration
NUM_LEDS = 256  # updated by init_strip_leds_from_wifi_config() from wifi_config num_leds
LED_BRIGHTNESS = 0.2
STARTUP_BRIGHTNESS = 0.2

# Default display settings
DEFAULT_DISPLAY_TYPE = "OLED"
DEFAULT_LED_MATRIX_BRIGHTNESS = 0.1
DEFAULT_LED_MATRIX_PIN = 1
# METAR airport strip (WS2812) data pin - same as main.py LED_PIN / wifi_config "led_pin"
DEFAULT_LED_PIN = 0
DEFAULT_MIN_BRIGHTNESS = 2
DEFAULT_MAX_BRIGHTNESS = 15
DEFAULT_BATCH_SIZE = 3
# Physical WS2812 count on main strip (led_pin / wifi_config "led_pin", default 0). Not batch_size (METAR fetch chunking).
DEFAULT_NUM_LEDS_STRIP = 256
DEFAULT_MATRIX_ONLY = False  # When False: strip shows weather effects; when True: only LED matrix scrolls
# When True: matrix scrolls "ICAO=CATEGORY" then METAR; when False: METAR only (category still from strip color)
DEFAULT_MATRIX_SCROLL_CATEGORY = True
DEFAULT_SCROLL_SPEED = 0.08  # Seconds between scroll steps (lower = faster)
DEFAULT_MATRIX_WIRING = "SNAKE_COLUMN"  # ROW_MAJOR, COLUMN_MAJOR, SNAKE_ROW, SNAKE_COLUMN
DEFAULT_SCROLL_PAUSE_BEFORE = 0.75  # Seconds to pause before text scrolls
DEFAULT_CYCLE_DELAY = 10  # Seconds between full airport list cycles (5-1800)
VALID_MATRIX_WIRING = ("ROW_MAJOR", "COLUMN_MAJOR", "SNAKE_ROW", "SNAKE_COLUMN")
# All 24 wx codes from main.py - all enabled by default
WX_TAGS = ["BR", "-RA", "RA", "+RA", "-SN", "SN", "+SN", "SHSN", "LTG", "DSNT", "WND", "FG", "FZFG", "FZFD", "CLR", "CC", "CA", "CG", "VCTS", "TS", "$", "FC", "+FC", "TORNADO"]
DEFAULT_WEATHER_ENABLED = {code: True for code in WX_TAGS}

# Sleep schedule (same keys as main.py / wifi_config.json); matches Android app
DEFAULT_SLEEP_SCHEDULE = {
    'sleep_enabled': False,
    'sleep_at_hour': 22,
    'sleep_at_minute': 0,
    'wake_at_hour': 6,
    'wake_at_minute': 0,
    'sleep_matrix': True,
    'sleep_leds': True,
    'sleep_oled': True,
    'timezone_offset_hours': 0,
    'timezone_auto': True,
    'weekend_mode_enabled': False,
    'weekend_off_weekday': 4,
    'weekend_off_hour': 18,
    'weekend_off_minute': 0,
    'weekend_on_weekday': 0,
    'weekend_on_hour': 6,
    'weekend_on_minute': 0,
}

def _parse_sleep_schedule_from_json(config):
    out = {}
    for k in DEFAULT_SLEEP_SCHEDULE:
        out[k] = DEFAULT_SLEEP_SCHEDULE[k]
    if not isinstance(config, dict):
        return out
    try:
        if 'sleep_enabled' in config:
            out['sleep_enabled'] = bool(config['sleep_enabled'])
        if 'sleep_at_hour' in config:
            out['sleep_at_hour'] = max(0, min(23, int(config['sleep_at_hour'])))
        if 'sleep_at_minute' in config:
            out['sleep_at_minute'] = max(0, min(59, int(config['sleep_at_minute'])))
        if 'wake_at_hour' in config:
            out['wake_at_hour'] = max(0, min(23, int(config['wake_at_hour'])))
        if 'wake_at_minute' in config:
            out['wake_at_minute'] = max(0, min(59, int(config['wake_at_minute'])))
        if 'sleep_matrix' in config:
            out['sleep_matrix'] = bool(config['sleep_matrix'])
        if 'sleep_leds' in config:
            out['sleep_leds'] = bool(config['sleep_leds'])
        if 'sleep_oled' in config:
            out['sleep_oled'] = bool(config['sleep_oled'])
        if 'timezone_offset_hours' in config:
            out['timezone_offset_hours'] = max(-12, min(14, float(config['timezone_offset_hours'])))
        if 'timezone_auto' in config:
            ta = config['timezone_auto']
            out['timezone_auto'] = (
                ta.lower() in ('true', '1', 'yes', 'on') if isinstance(ta, str) else bool(ta)
            )
        if 'weekend_mode_enabled' in config:
            out['weekend_mode_enabled'] = bool(config['weekend_mode_enabled'])
        if 'weekend_off_weekday' in config:
            out['weekend_off_weekday'] = max(0, min(6, int(config['weekend_off_weekday'])))
        if 'weekend_off_hour' in config:
            out['weekend_off_hour'] = max(0, min(23, int(config['weekend_off_hour'])))
        if 'weekend_off_minute' in config:
            out['weekend_off_minute'] = max(0, min(59, int(config['weekend_off_minute'])))
        if 'weekend_on_weekday' in config:
            out['weekend_on_weekday'] = max(0, min(6, int(config['weekend_on_weekday'])))
        if 'weekend_on_hour' in config:
            out['weekend_on_hour'] = max(0, min(23, int(config['weekend_on_hour'])))
        if 'weekend_on_minute' in config:
            out['weekend_on_minute'] = max(0, min(59, int(config['weekend_on_minute'])))
    except Exception:
        pass
    return out

def _parse_sleep_schedule_from_form(params):
    out = {}
    for k in DEFAULT_SLEEP_SCHEDULE:
        out[k] = DEFAULT_SLEEP_SCHEDULE[k]
    def _ti(key, default, lo, hi):
        try:
            raw = params.get(key)
            if raw is None or raw == '':
                return default
            s = str(raw).strip()
            if s == '':
                return default
            return max(lo, min(hi, int(float(s))))
        except Exception:
            return default
    try:
        sv = str(params.get('sleep_enabled', '') or '').lower()
        out['sleep_enabled'] = sv in ('1', 'on', 'true', 'yes')
        out['sleep_at_hour'] = _ti('sleep_at_hour', 22, 0, 23)
        out['sleep_at_minute'] = _ti('sleep_at_minute', 0, 0, 59)
        out['wake_at_hour'] = _ti('wake_at_hour', 6, 0, 23)
        out['wake_at_minute'] = _ti('wake_at_minute', 0, 0, 59)
        for key in ('sleep_matrix', 'sleep_leds', 'sleep_oled'):
            sv = str(params.get(key, '1') or '1').lower()
            out[key] = sv in ('1', 'on', 'true', 'yes')
        try:
            out['timezone_offset_hours'] = max(-12, min(14, float(params.get('timezone_offset_hours', 0) or 0)))
        except Exception:
            out['timezone_offset_hours'] = 0
        tav = str(params.get('timezone_auto', '1') or '1').lower()
        out['timezone_auto'] = tav in ('1', 'on', 'true', 'yes')
        wmv = str(params.get('weekend_mode_enabled', '') or '').lower()
        out['weekend_mode_enabled'] = wmv in ('1', 'on', 'true', 'yes')
        out['weekend_off_weekday'] = _ti('weekend_off_weekday', 4, 0, 6)
        out['weekend_off_hour'] = _ti('weekend_off_hour', 18, 0, 23)
        out['weekend_off_minute'] = _ti('weekend_off_minute', 0, 0, 59)
        out['weekend_on_weekday'] = _ti('weekend_on_weekday', 0, 0, 6)
        out['weekend_on_hour'] = _ti('weekend_on_hour', 6, 0, 23)
        out['weekend_on_minute'] = _ti('weekend_on_minute', 0, 0, 59)
    except Exception:
        pass
    return out

led = None
leds_initialized = False


def init_strip_leds_from_wifi_config():
    """(Re)create METAR strip NeoPixel from wifi_config.json led_pin / num_leds for AP/status LEDs."""
    global led, leds_initialized, NUM_LEDS
    pin = DEFAULT_LED_PIN
    n = DEFAULT_NUM_LEDS_STRIP
    try:
        with open(CONFIG_FILE, "r") as f:
            cfg = json.load(f)
        pin = max(0, min(28, int(cfg.get("led_pin", DEFAULT_LED_PIN))))
        n = max(1, min(480, int(cfg.get("num_leds", DEFAULT_NUM_LEDS_STRIP))))
    except Exception:
        pass
    try:
        led = neopixel.NeoPixel(machine.Pin(pin), n)
        NUM_LEDS = n
        leds_initialized = True
        print("WiFi manager strip: GPIO", pin, "x", n, "LEDs")
    except Exception as e:
        leds_initialized = False
        print("Error initializing strip LEDs:", e)


# Do not init NeoPixel at import time — main.py only needs constants; strip init
# runs when start() enters AP/setup (avoids fragmenting TLS heap on normal boot).

def set_leds(r, g, b, brightness_override=None):
    if not leds_initialized or led is None:
        return
    brightness_factor = brightness_override if brightness_override is not None else LED_BRIGHTNESS
    r_scaled = max(0, min(255, int(r * brightness_factor)))
    g_scaled = max(0, min(255, int(g * brightness_factor)))
    b_scaled = max(0, min(255, int(b * brightness_factor)))
    for i in range(NUM_LEDS):
        led[i] = (r_scaled, g_scaled, b_scaled)
    led.write()

def clear_leds():
    if leds_initialized and led is not None:
        for i in range(NUM_LEDS):
            led[i] = (0, 0, 0)
        led.write()

# LED matrix dimensions (same as main.py)
MATRIX_WIDTH = 32
MATRIX_HEIGHT = 8
MATRIX_NUM_LEDS = MATRIX_WIDTH * MATRIX_HEIGHT

def get_matrix_pixel_index(x, y, wiring):
    """Return linear pixel index for (x, y) given wiring pattern."""
    w = MATRIX_WIDTH
    h = MATRIX_HEIGHT
    if not (0 <= x < w and 0 <= y < h):
        return 0
    wiring = (wiring or "SNAKE_COLUMN").upper()
    if wiring == "ROW_MAJOR":
        return y * w + x
    if wiring == "COLUMN_MAJOR":
        return x * h + y
    if wiring == "SNAKE_ROW":
        return (y * w + x) if (y % 2 == 0) else (y * w + (w - 1 - x))
    if wiring == "SNAKE_COLUMN":
        return (x * h + y) if (x % 2 == 0) else (x * h + (h - 1 - y))
    return y * w + x

def set_matrix_corners_blue():
    """Light the 4 corners of the LED matrix blue in AP mode. Uses config or defaults."""
    try:
        config = {}
        try:
            with open(CONFIG_FILE, 'r') as f:
                config = json.load(f)
        except Exception:
            pass
        pin = int(config.get('led_matrix_pin', DEFAULT_LED_MATRIX_PIN))
        wiring = str(config.get('matrix_wiring', DEFAULT_MATRIX_WIRING)).upper()
        if wiring not in VALID_MATRIX_WIRING:
            wiring = DEFAULT_MATRIX_WIRING
        brightness = float(config.get('led_matrix_brightness', DEFAULT_LED_MATRIX_BRIGHTNESS))
        matrix = neopixel.NeoPixel(machine.Pin(pin), MATRIX_NUM_LEDS)
        r, g, b = 0, 0, int(40 * max(0.1, min(1.0, brightness)))
        corners = [(0, 0), (MATRIX_WIDTH - 1, 0), (0, MATRIX_HEIGHT - 1), (MATRIX_WIDTH - 1, MATRIX_HEIGHT - 1)]
        for (cx, cy) in corners:
            idx = get_matrix_pixel_index(cx, cy, wiring)
            matrix[idx] = (r, g, b)
        matrix.write()
        print("LED matrix: 4 corners set to blue (AP mode)")
    except Exception as e:
        print("Could not set matrix corners (AP mode):", e)

def create_ap():
    print("Setting up access point...")
    init_strip_leds_from_wifi_config()
    set_leds(10, 10, 0, STARTUP_BRIGHTNESS)
    sta_if = network.WLAN(network.STA_IF)
    if sta_if.active():
        sta_if.active(False)
        time.sleep(1)
    ap_if = network.WLAN(network.AP_IF)
    ap_if.active(False)
    time.sleep(1)
    try:
        ap_if.config(essid=AP_SSID, password=AP_PASSWORD, authmode=network.AUTH_WPA_WPA2_PSK)
    except Exception as e:
        print("Error configuring AP:", e)
        try:
            ap_if.config(essid=AP_SSID, password=AP_PASSWORD)
        except Exception as e2:
            print("Error with simpler AP config:", e2)
    ap_if.active(True)
    time.sleep(2)
    if ap_if.active():
        print("AP active with SSID:", ap_if.config('essid'))
        print("AP IP address:", ap_if.ifconfig()[0])
        set_leds(0, 0, 15)
        set_matrix_corners_blue()
        return ap_if
    else:
        print("Failed to activate AP")
        set_leds(15, 0, 0)
        return None


def _saved_sta_ssid():
    """Return saved home-router SSID from wifi_config.json, or ''."""
    try:
        with open(CONFIG_FILE, "r") as f:
            cfg = json.load(f)
        return str(cfg.get("ssid") or "").strip()
    except Exception:
        return ""


def _ap_client_count(ap_if):
    """How many stations are associated to the setup AP. -1 if unknown."""
    if ap_if is None:
        return -1
    try:
        st = ap_if.status("stations")
        if st is None:
            return 0
        return len(st)
    except Exception:
        return -1


def _bump_ap_idle_deadline_ms(idle_reboot_s):
    return time.ticks_add(time.ticks_ms(), int(idle_reboot_s) * 1000)


def urldecode(string):
    string = string.replace('+', ' ')
    result = ''
    i = 0
    while i < len(string):
        if string[i] == '%':
            try:
                result += chr(int(string[i+1:i+3], 16))
                i += 3
            except:
                result += string[i]
                i += 1
        elif string[i] == '&':
            break
        else:
            result += string[i]
            i += 1
    return result

def _http_header_value(request, header_name):
    """Return first header value (case-insensitive header name), or ''."""
    try:
        prefix = (header_name.strip() + ':').lower()
        for line in request.split('\r\n'):
            if line and line.lower().startswith(prefix):
                return line.split(':', 1)[1].strip()
    except Exception:
        pass
    return ''

def _content_length_int(request):
    """Parse Content-Length header (any case)."""
    try:
        v = _http_header_value(request, 'content-length')
        if v:
            return int(v.strip())
    except Exception:
        pass
    return None

def optional_physical_led_count_from_request(request):
    """Parse optional physical_led_count from JSON or form body (longer chain than num_leds)."""
    try:
        ct = _http_header_value(request, 'content-type').lower()
        i = request.find('\r\n\r\n')
        if i < 0:
            return None
        body = request[i + 4:]
        if 'application/json' in ct:
            data = json.loads(body)
            v = data.get('physical_led_count')
            if v is None or v == '':
                return None
            return max(1, min(480, int(float(v))))
        if 'application/x-www-form-urlencoded' in ct:
            for part in body.split('&'):
                if part.startswith('physical_led_count='):
                    val = urldecode(part.split('=', 1)[1])
                    if val is None or str(val).strip() == '':
                        return None
                    return max(1, min(480, int(float(val))))
    except Exception:
        pass
    return None

def parse_request_data(request):
    """Parse both form data and JSON requests. Returns (ssid, password, display..., led_pin, sleep_schedule)."""
    try:
        print("Parsing request data...")
        ct = _http_header_value(request, 'content-type').lower()
        # Check if it's a JSON request (from Android app)
        if 'application/json' in ct:
            print("Detected JSON request")
            json_start = request.find('\r\n\r\n') + 4
            json_data = request[json_start:]
            print("JSON body length:", len(json_data))
            try:
                config = json.loads(json_data)
                ssid_val = (config.get('ssid') or '').strip() if config.get('ssid') is not None else ''
                password_val = config.get('password')
                if password_val is not None and not isinstance(password_val, str):
                    password_val = str(password_val)
                elif password_val is None:
                    password_val = ''
                if ssid_val and 'password' in config:
                    display_type = config.get('display_type', DEFAULT_DISPLAY_TYPE)
                    try:
                        led_matrix_brightness = float(config.get('led_matrix_brightness', DEFAULT_LED_MATRIX_BRIGHTNESS))
                    except (TypeError, ValueError):
                        led_matrix_brightness = DEFAULT_LED_MATRIX_BRIGHTNESS
                    try:
                        led_matrix_pin = int(config.get('led_matrix_pin', DEFAULT_LED_MATRIX_PIN))
                    except (TypeError, ValueError):
                        led_matrix_pin = DEFAULT_LED_MATRIX_PIN
                    try:
                        batch_size = int(config.get('batch_size', DEFAULT_BATCH_SIZE))
                        batch_size = max(1, min(20, batch_size))
                    except (TypeError, ValueError):
                        batch_size = DEFAULT_BATCH_SIZE
                    try:
                        min_brightness = int(config.get('min_brightness', DEFAULT_MIN_BRIGHTNESS))
                        min_brightness = max(0, min(255, min_brightness))
                    except (TypeError, ValueError):
                        min_brightness = DEFAULT_MIN_BRIGHTNESS
                    try:
                        max_brightness = int(config.get('max_brightness', DEFAULT_MAX_BRIGHTNESS))
                        max_brightness = max(0, min(255, max_brightness))
                    except (TypeError, ValueError):
                        max_brightness = DEFAULT_MAX_BRIGHTNESS
                    weather_enabled = config.get('weather_enabled', DEFAULT_WEATHER_ENABLED)
                    if isinstance(weather_enabled, dict):
                        weather_enabled = {str(k): bool(v) for k, v in weather_enabled.items()}
                    else:
                        weather_enabled = dict(DEFAULT_WEATHER_ENABLED)
                    matrix_only = bool(config.get('matrix_only', DEFAULT_MATRIX_ONLY))
                    _msc = config.get('matrix_scroll_category', DEFAULT_MATRIX_SCROLL_CATEGORY)
                    matrix_scroll_category = _msc.lower() in ('true', '1', 'yes', 'on') if isinstance(_msc, str) else bool(_msc)
                    try:
                        scroll_speed = float(config.get('scroll_speed', DEFAULT_SCROLL_SPEED))
                        scroll_speed = max(0.03, min(0.2, scroll_speed))
                    except (TypeError, ValueError):
                        scroll_speed = DEFAULT_SCROLL_SPEED
                    matrix_wiring = str(config.get('matrix_wiring', DEFAULT_MATRIX_WIRING)).upper()
                    if matrix_wiring not in VALID_MATRIX_WIRING:
                        matrix_wiring = DEFAULT_MATRIX_WIRING
                    try:
                        scroll_pause_before = max(0, min(2, float(config.get('scroll_pause_before', DEFAULT_SCROLL_PAUSE_BEFORE))))
                    except (TypeError, ValueError):
                        scroll_pause_before = DEFAULT_SCROLL_PAUSE_BEFORE
                    try:
                        cycle_delay = max(5, min(1800, int(float(config.get('cycle_delay', DEFAULT_CYCLE_DELAY)))))
                    except (TypeError, ValueError):
                        cycle_delay = DEFAULT_CYCLE_DELAY
                    try:
                        num_leds = int(config.get('num_leds', DEFAULT_NUM_LEDS_STRIP))
                        num_leds = max(1, min(480, num_leds))
                    except (TypeError, ValueError):
                        num_leds = DEFAULT_NUM_LEDS_STRIP
                    try:
                        led_pin = int(config.get('led_pin', DEFAULT_LED_PIN))
                        led_pin = max(0, min(28, led_pin))
                    except (TypeError, ValueError):
                        led_pin = DEFAULT_LED_PIN
                    print("Parsed password length:", len(password_val))
                    sleep_sched = _parse_sleep_schedule_from_json(config)
                    return (ssid_val, password_val, display_type,
                            led_matrix_brightness, led_matrix_pin, min_brightness, max_brightness, batch_size, weather_enabled, matrix_only, matrix_scroll_category, scroll_speed, matrix_wiring, scroll_pause_before, cycle_delay, num_leds, led_pin, sleep_sched)
            except Exception as e:
                print("JSON parsing error:", e)
            return (None, None, DEFAULT_DISPLAY_TYPE, DEFAULT_LED_MATRIX_BRIGHTNESS, DEFAULT_LED_MATRIX_PIN,
                    DEFAULT_MIN_BRIGHTNESS, DEFAULT_MAX_BRIGHTNESS, DEFAULT_BATCH_SIZE, DEFAULT_WEATHER_ENABLED, DEFAULT_MATRIX_ONLY, DEFAULT_MATRIX_SCROLL_CATEGORY, DEFAULT_SCROLL_SPEED, DEFAULT_MATRIX_WIRING, DEFAULT_SCROLL_PAUSE_BEFORE, DEFAULT_CYCLE_DELAY, DEFAULT_NUM_LEDS_STRIP, DEFAULT_LED_PIN, dict(DEFAULT_SLEEP_SCHEDULE))

        # Form POST from browser (charset may follow; Content-Type: is often lowercase)
        if 'application/x-www-form-urlencoded' in ct:
            print("Detected form data request")
            form_data_start = request.find('\r\n\r\n') + 4
            form_data = request[form_data_start:]
            params = {}
            for param in form_data.split('&'):
                if '=' in param:
                    key, value = param.split('=', 1)
                    params[key] = urldecode(value)
            ssid = (params.get('ssid') or '').strip() or None
            password = params.get('password') or None
            display_type = params.get('display_type', DEFAULT_DISPLAY_TYPE)
            try:
                led_matrix_brightness = float(params.get('led_matrix_brightness', DEFAULT_LED_MATRIX_BRIGHTNESS))
            except (TypeError, ValueError):
                led_matrix_brightness = DEFAULT_LED_MATRIX_BRIGHTNESS
            try:
                led_matrix_pin = int(params.get('led_matrix_pin', DEFAULT_LED_MATRIX_PIN))
            except (TypeError, ValueError):
                led_matrix_pin = DEFAULT_LED_MATRIX_PIN
            try:
                batch_size = max(1, min(20, int(params.get('batch_size', DEFAULT_BATCH_SIZE))))
            except (TypeError, ValueError):
                batch_size = DEFAULT_BATCH_SIZE
            try:
                min_brightness = max(0, min(255, int(params.get('min_brightness', DEFAULT_MIN_BRIGHTNESS))))
            except (TypeError, ValueError):
                min_brightness = DEFAULT_MIN_BRIGHTNESS
            try:
                max_brightness = max(0, min(255, int(params.get('max_brightness', DEFAULT_MAX_BRIGHTNESS))))
            except (TypeError, ValueError):
                max_brightness = DEFAULT_MAX_BRIGHTNESS
            matrix_only = params.get('matrix_only', str(DEFAULT_MATRIX_ONLY)).lower() in ('true', '1', 'yes', 'on')
            # Form uses inverted checkbox so default = scroll category line (see Setup HTML).
            _skip_cat = params.get('skip_matrix_category_scroll', '').lower() in ('true', '1', 'yes', 'on')
            matrix_scroll_category = not _skip_cat
            try:
                scroll_speed = max(0.03, min(0.2, float(params.get('scroll_speed', DEFAULT_SCROLL_SPEED))))
            except (TypeError, ValueError):
                scroll_speed = DEFAULT_SCROLL_SPEED
            matrix_wiring = str(params.get('matrix_wiring', DEFAULT_MATRIX_WIRING)).upper()
            if matrix_wiring not in VALID_MATRIX_WIRING:
                matrix_wiring = DEFAULT_MATRIX_WIRING
            try:
                scroll_pause_before = max(0, min(2, float(params.get('scroll_pause_before', DEFAULT_SCROLL_PAUSE_BEFORE))))
            except (TypeError, ValueError):
                scroll_pause_before = DEFAULT_SCROLL_PAUSE_BEFORE
            try:
                cycle_delay = max(5, min(1800, int(float(params.get('cycle_delay', DEFAULT_CYCLE_DELAY)))))
            except (TypeError, ValueError):
                cycle_delay = DEFAULT_CYCLE_DELAY
            try:
                num_leds = max(1, min(480, int(params.get('num_leds', DEFAULT_NUM_LEDS_STRIP))))
            except (TypeError, ValueError):
                num_leds = DEFAULT_NUM_LEDS_STRIP
            try:
                led_pin = int(params.get('led_pin', DEFAULT_LED_PIN))
                led_pin = max(0, min(28, led_pin))
            except (TypeError, ValueError):
                led_pin = DEFAULT_LED_PIN
            sleep_sched = _parse_sleep_schedule_from_form(params)
            return (ssid, password, display_type, led_matrix_brightness, led_matrix_pin, min_brightness, max_brightness, batch_size, DEFAULT_WEATHER_ENABLED, matrix_only, matrix_scroll_category, scroll_speed, matrix_wiring, scroll_pause_before, cycle_delay, num_leds, led_pin, sleep_sched)

        print("No recognized Content-Type in request")
        return (None, None, DEFAULT_DISPLAY_TYPE, DEFAULT_LED_MATRIX_BRIGHTNESS, DEFAULT_LED_MATRIX_PIN,
                DEFAULT_MIN_BRIGHTNESS, DEFAULT_MAX_BRIGHTNESS, DEFAULT_BATCH_SIZE, DEFAULT_WEATHER_ENABLED, DEFAULT_MATRIX_ONLY, DEFAULT_MATRIX_SCROLL_CATEGORY, DEFAULT_SCROLL_SPEED, DEFAULT_MATRIX_WIRING, DEFAULT_SCROLL_PAUSE_BEFORE, DEFAULT_CYCLE_DELAY, DEFAULT_NUM_LEDS_STRIP, DEFAULT_LED_PIN, dict(DEFAULT_SLEEP_SCHEDULE))
    except Exception as e:
        print("Error parsing request data:", e)
        return (None, None, DEFAULT_DISPLAY_TYPE, DEFAULT_LED_MATRIX_BRIGHTNESS, DEFAULT_LED_MATRIX_PIN,
                DEFAULT_MIN_BRIGHTNESS, DEFAULT_MAX_BRIGHTNESS, DEFAULT_BATCH_SIZE, DEFAULT_WEATHER_ENABLED, DEFAULT_MATRIX_ONLY, DEFAULT_MATRIX_SCROLL_CATEGORY, DEFAULT_SCROLL_SPEED, DEFAULT_MATRIX_WIRING, DEFAULT_SCROLL_PAUSE_BEFORE, DEFAULT_CYCLE_DELAY, DEFAULT_NUM_LEDS_STRIP, DEFAULT_LED_PIN, dict(DEFAULT_SLEEP_SCHEDULE))

def parse_alt_wifi_from_request(request):
    """Optional fallback network from JSON or form: (ssid2, password2). Empty strings if absent."""
    try:
        ct = _http_header_value(request, "content-type").lower()
        if "application/json" in ct:
            json_start = request.find("\r\n\r\n") + 4
            config = json.loads(request[json_start:] or "{}")
            ssid2 = (config.get("ssid2") or "").strip() if config.get("ssid2") is not None else ""
            password2 = config.get("password2")
            if password2 is not None and not isinstance(password2, str):
                password2 = str(password2)
            elif password2 is None:
                password2 = ""
            if "ssid2" not in config and "password2" not in config:
                return None, None
            return ssid2, password2
        if "application/x-www-form-urlencoded" in ct:
            form_data_start = request.find("\r\n\r\n") + 4
            params = {}
            for param in (request[form_data_start:] or "").split("&"):
                if "=" in param:
                    key, value = param.split("=", 1)
                    params[key] = urldecode(value)
            return (params.get("ssid2") or "").strip(), params.get("password2") or ""
    except Exception as e:
        print("parse_alt_wifi:", e)
    return None, None


def save_wifi_config(ssid, password, display_type=DEFAULT_DISPLAY_TYPE,
                     led_matrix_brightness=DEFAULT_LED_MATRIX_BRIGHTNESS,
                     led_matrix_pin=DEFAULT_LED_MATRIX_PIN,
                     min_brightness=DEFAULT_MIN_BRIGHTNESS,
                     max_brightness=DEFAULT_MAX_BRIGHTNESS,
                     batch_size=DEFAULT_BATCH_SIZE,
                     weather_enabled=None,
                     matrix_only=DEFAULT_MATRIX_ONLY,
                     matrix_scroll_category=DEFAULT_MATRIX_SCROLL_CATEGORY,
                     scroll_speed=DEFAULT_SCROLL_SPEED,
                     matrix_wiring=DEFAULT_MATRIX_WIRING,
                     scroll_pause_before=DEFAULT_SCROLL_PAUSE_BEFORE,
                     cycle_delay=DEFAULT_CYCLE_DELAY,
                     num_leds=DEFAULT_NUM_LEDS_STRIP,
                     led_pin=DEFAULT_LED_PIN,
                     physical_led_count=None,
                     sleep_schedule=None,
                     ssid2=None,
                     password2=None):
    try:
        try:
            with open(CONFIG_FILE, 'r') as f:
                prev_cfg = json.load(f)
        except Exception:
            prev_cfg = {}
        if weather_enabled is None:
            weather_enabled = DEFAULT_WEATHER_ENABLED
        if not isinstance(weather_enabled, dict):
            weather_enabled = dict(DEFAULT_WEATHER_ENABLED)
        scroll_speed = max(0.03, min(0.2, float(scroll_speed)))
        matrix_wiring = str(matrix_wiring).upper()
        if matrix_wiring not in VALID_MATRIX_WIRING:
            matrix_wiring = DEFAULT_MATRIX_WIRING
        scroll_pause_before = max(0, min(2, float(scroll_pause_before)))
        cycle_delay = max(5, min(1800, int(cycle_delay)))
        led_pin = max(0, min(28, int(led_pin)))
        config = {
            'ssid': ssid,
            'password': password,
            'display_type': display_type,
            'led_matrix_brightness': led_matrix_brightness,
            'led_matrix_pin': led_matrix_pin,
            'led_pin': led_pin,
            'min_brightness': max(0, min(255, int(min_brightness))),
            'max_brightness': max(0, min(255, int(max_brightness))),
            'batch_size': max(1, min(20, int(batch_size))),
            'weather_enabled': {str(k): bool(v) for k, v in weather_enabled.items()},
            'matrix_only': bool(matrix_only),
            'matrix_scroll_category': bool(matrix_scroll_category),
            'scroll_speed': scroll_speed,
            'matrix_wiring': matrix_wiring,
            'scroll_pause_before': scroll_pause_before,
            'cycle_delay': cycle_delay,
            'num_leds': max(1, min(480, int(num_leds)))
        }
        if ssid2 is not None:
            config['ssid2'] = str(ssid2).strip()
            config['password2'] = '' if password2 is None else str(password2)
        else:
            config['ssid2'] = str(prev_cfg.get('ssid2') or '')
            config['password2'] = str(prev_cfg.get('password2') or '')
        if physical_led_count is not None:
            config['physical_led_count'] = max(1, min(480, int(physical_led_count)))
        elif 'physical_led_count' in prev_cfg:
            config['physical_led_count'] = prev_cfg['physical_led_count']
        if sleep_schedule is not None:
            for k in DEFAULT_SLEEP_SCHEDULE:
                if k in sleep_schedule:
                    config[k] = sleep_schedule[k]
        else:
            for k in DEFAULT_SLEEP_SCHEDULE:
                if k in prev_cfg:
                    config[k] = prev_cfg[k]
        # Never shrink file: merge keys missing from this save (truncated POST, etc.)
        for k, v in prev_cfg.items():
            if k not in config:
                config[k] = v
        with open(CONFIG_FILE, 'w') as f:
            json.dump(config, f)
        print("WiFi configuration saved for SSID:", ssid, "password length:", len(password) if password else 0)
        if config.get('ssid2'):
            print("Fallback SSID:", config.get('ssid2'), "password length:", len(config.get('password2') or ''))
        return True
    except Exception as e:
        print("Error saving WiFi config:", e)
        return False

def update_display_config_only(display_type, led_matrix_brightness, led_matrix_pin, min_brightness, max_brightness,
                               batch_size, matrix_only, matrix_scroll_category, scroll_speed, matrix_wiring, scroll_pause_before, cycle_delay,
                               num_leds=DEFAULT_NUM_LEDS_STRIP, led_pin=DEFAULT_LED_PIN, physical_led_count=None,
                               sleep_schedule=None, ssid2=None, password2=None):
    """Update only display/batch settings; keep existing ssid/password. Used when browser form has no WiFi fields."""
    try:
        config = {}
        try:
            with open(CONFIG_FILE, 'r') as f:
                config = json.load(f)
        except Exception:
            pass
        config['display_type'] = display_type
        config['led_matrix_brightness'] = led_matrix_brightness
        config['led_matrix_pin'] = int(led_matrix_pin)
        config['led_pin'] = max(0, min(28, int(led_pin)))
        config['min_brightness'] = max(0, min(255, int(min_brightness)))
        config['max_brightness'] = max(0, min(255, int(max_brightness)))
        config['batch_size'] = max(1, min(20, int(batch_size)))
        config['matrix_only'] = bool(matrix_only)
        config['matrix_scroll_category'] = bool(matrix_scroll_category)
        config['scroll_speed'] = max(0.03, min(0.2, float(scroll_speed)))
        config['matrix_wiring'] = str(matrix_wiring).upper() if str(matrix_wiring).upper() in VALID_MATRIX_WIRING else DEFAULT_MATRIX_WIRING
        config['scroll_pause_before'] = max(0, min(2, float(scroll_pause_before)))
        config['cycle_delay'] = max(5, min(1800, int(cycle_delay)))
        config['num_leds'] = max(1, min(480, int(num_leds)))
        if physical_led_count is not None:
            config['physical_led_count'] = max(1, min(480, int(physical_led_count)))
        if 'weather_enabled' not in config:
            config['weather_enabled'] = dict(DEFAULT_WEATHER_ENABLED)
        if sleep_schedule is not None:
            for k in DEFAULT_SLEEP_SCHEDULE:
                if k in sleep_schedule:
                    config[k] = sleep_schedule[k]
        if ssid2 is not None:
            _s2 = str(ssid2).strip()
            if _s2:
                config['ssid2'] = _s2
                config['password2'] = '' if password2 is None else str(password2)
                print("Fallback WiFi updated:", config['ssid2'])
        with open(CONFIG_FILE, 'w') as f:
            json.dump(config, f)
        print("Display/config updated (no primary WiFi change)")
        return True
    except Exception as e:
        print("Error updating display config:", e)
        return False

def _normalize_config_for_json_api(config):
    """Coerce wifi_config values to int/float/bool so JSON parses as numbers in browsers (not strings)."""
    def _gi(key, default, lo, hi):
        v = config.get(key, default)
        try:
            n = int(float(v))
        except (TypeError, ValueError):
            n = default
        return max(lo, min(hi, n))

    def _gf(key, default, lo, hi):
        v = config.get(key, default)
        try:
            x = float(v)
        except (TypeError, ValueError):
            x = default
        return max(lo, min(hi, x))

    def _gb(key, default):
        v = config.get(key, default)
        if isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return bool(v)
        s = str(v).lower()
        if s in ('1', 'true', 'yes', 'on'):
            return True
        if s in ('0', 'false', 'no', 'off', ''):
            return False
        return default

    we = config.get('weather_enabled', DEFAULT_WEATHER_ENABLED)
    if not isinstance(we, dict):
        we = dict(DEFAULT_WEATHER_ENABLED)
    else:
        we = {str(k): bool(v) for k, v in we.items()}
        for code in WX_TAGS:
            if code not in we:
                we[code] = True
    plc = config.get('physical_led_count')
    if plc is not None and plc != '':
        try:
            plc = max(1, min(480, int(float(plc))))
        except (TypeError, ValueError):
            plc = None
    else:
        plc = None
    return {
        'ssid': str(config.get('ssid') or ''),
        'ssid2': str(config.get('ssid2') or ''),
        'display_type': str(config.get('display_type', DEFAULT_DISPLAY_TYPE)),
        'led_matrix_brightness': _gf('led_matrix_brightness', DEFAULT_LED_MATRIX_BRIGHTNESS, 0.0, 1.0),
        'led_matrix_pin': _gi('led_matrix_pin', DEFAULT_LED_MATRIX_PIN, 0, 28),
        'led_pin': _gi('led_pin', DEFAULT_LED_PIN, 0, 28),
        'min_brightness': _gi('min_brightness', DEFAULT_MIN_BRIGHTNESS, 0, 255),
        'max_brightness': _gi('max_brightness', DEFAULT_MAX_BRIGHTNESS, 0, 255),
        'batch_size': _gi('batch_size', DEFAULT_BATCH_SIZE, 1, 20),
        'matrix_only': _gb('matrix_only', DEFAULT_MATRIX_ONLY),
        'neighbor_wx_flash': _gb('neighbor_wx_flash', True),
        'fetch_past_future': _gb('fetch_past_future', True),
        'matrix_scroll_category': _gb('matrix_scroll_category', DEFAULT_MATRIX_SCROLL_CATEGORY),
        'scroll_speed': _gf('scroll_speed', DEFAULT_SCROLL_SPEED, 0.03, 0.2),
        'matrix_wiring': str(config.get('matrix_wiring', DEFAULT_MATRIX_WIRING)).upper() if str(config.get('matrix_wiring', DEFAULT_MATRIX_WIRING)).upper() in VALID_MATRIX_WIRING else DEFAULT_MATRIX_WIRING,
        'scroll_pause_before': _gf('scroll_pause_before', DEFAULT_SCROLL_PAUSE_BEFORE, 0.0, 2.0),
        'cycle_delay': _gi('cycle_delay', DEFAULT_CYCLE_DELAY, 5, 1800),
        'num_leds': _gi('num_leds', DEFAULT_NUM_LEDS_STRIP, 1, 480),
        'physical_led_count': plc,
        'weather_enabled': we,
        'sleep_enabled': _gb('sleep_enabled', False),
        'sleep_at_hour': _gi('sleep_at_hour', 22, 0, 23),
        'sleep_at_minute': _gi('sleep_at_minute', 0, 0, 59),
        'wake_at_hour': _gi('wake_at_hour', 6, 0, 23),
        'wake_at_minute': _gi('wake_at_minute', 0, 0, 59),
        'sleep_matrix': _gb('sleep_matrix', True),
        'sleep_leds': _gb('sleep_leds', True),
        'sleep_oled': _gb('sleep_oled', True),
        'timezone_offset_hours': _gf('timezone_offset_hours', 0, -12, 14),
        'timezone_auto': _gb('timezone_auto', True),
        'weekend_mode_enabled': _gb('weekend_mode_enabled', False),
        'weekend_off_weekday': _gi('weekend_off_weekday', 4, 0, 6),
        'weekend_off_hour': _gi('weekend_off_hour', 18, 0, 23),
        'weekend_off_minute': _gi('weekend_off_minute', 0, 0, 59),
        'weekend_on_weekday': _gi('weekend_on_weekday', 0, 0, 6),
        'weekend_on_hour': _gi('weekend_on_hour', 6, 0, 23),
        'weekend_on_minute': _gi('weekend_on_minute', 0, 0, 59),
    }

def send_json_response(conn, success, message=None, ip=None):
    response = {
        'success': success,
        'message': message if message else ('Success' if success else 'Failed'),
    }
    if ip:
        response['ip'] = ip
    body = json.dumps(response).encode('utf-8')
    conn.send('HTTP/1.1 200 OK\r\n')
    conn.send('Content-Type: application/json; charset=utf-8\r\n')
    conn.send('Content-Length: %d\r\n\r\n' % len(body))
    conn.sendall(body)

def send_html_page(conn, page_str):
    """Send HTML with UTF-8 and correct Content-Length in bytes."""
    body = page_str.encode('utf-8')
    conn.send('HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: %d\r\n\r\n' % len(body))
    conn.sendall(body)

def test_wifi_connection(ssid, password):
    print("Testing connection to:", ssid)
    init_strip_leds_from_wifi_config()
    set_leds(15, 15, 0, STARTUP_BRIGHTNESS)
    sta_if = network.WLAN(network.STA_IF)
    sta_if.active(False)
    time.sleep(1)
    sta_if.active(True)
    sta_if.connect(ssid, password)
    max_wait = 20
    while not sta_if.isconnected() and max_wait > 0:
        max_wait -= 1
        time.sleep(1)
    if sta_if.isconnected():
        ip = sta_if.ifconfig()[0]
        print("Successfully connected to", ssid, "IP:", ip)
        set_leds(0, 10, 0)
        time.sleep(1)
        sta_if.active(False)
        set_leds(0, 0, 15)
        return True, ip
    else:
        print("Failed to connect to", ssid)
        set_leds(15, 0, 0)
        time.sleep(1)
        set_leds(0, 0, 15)
        sta_if.active(False)
        return False, None

# Shared look with Great Lakes Lighthouses (navy / cream / amber)
_PAGE_CSS = (
    "body{font-family:Arial,sans-serif;background:#0B1F3A;color:#F4EBD0;margin:0;padding:16px;"
    "line-height:1.45;max-width:560px;margin-left:auto;margin-right:auto}"
    "h1{font-size:1.3rem;color:#E8A838;margin:0 0 12px}"
    "h2{font-size:1.05rem;color:#E8A838;margin-top:18px}"
    "a{color:#E8A838}"
    ".nav{display:flex;flex-wrap:wrap;gap:10px;margin:0 0 16px;padding-bottom:12px;border-bottom:1px solid #16324F}"
    ".nav a{color:#F4EBD0;text-decoration:none;font-size:.9rem}"
    ".nav a:hover{color:#E8A838}"
    ".config-section,.card,.info-box,.success-box{background:#16324F;padding:16px;margin:14px 0;"
    "border-radius:10px;text-align:left}"
    ".section-title{font-size:1rem;color:#E8A838;margin-bottom:12px;font-weight:bold}"
    ".form-group{margin-bottom:14px}"
    "label{display:block;margin-bottom:5px;font-weight:bold;color:#F4EBD0;font-size:.9rem}"
    "input,select,textarea{width:100%;box-sizing:border-box;padding:10px;margin-top:4px;"
    "border-radius:6px;border:0;font-size:16px;background:#0B1F3A;color:#F4EBD0}"
    "input[type=checkbox],input[type=range]{width:auto}"
    ".note{font-size:.8rem;color:#A8B5C4;margin-top:6px}"
    ".btn,button{margin-top:12px;width:100%;padding:12px;background:#E8A838;border:0;"
    "border-radius:8px;font-weight:bold;color:#0B1F3A;font-size:16px;cursor:pointer}"
    ".btn-secondary{background:#16324F;color:#F4EBD0;border:1px solid #E8A838}"
    ".row{display:flex;justify-content:space-between;align-items:center;padding:8px 0;"
    "border-bottom:1px solid #0B1F3A}"
    "#msg,.status{color:#E8A838;font-size:.9rem;min-height:1.2em;margin-top:10px;font-weight:bold}"
    ".info-box p{margin:8px 0}"
    ".error-box{background:#5a2030;border:1px solid #E8A838;color:#F4EBD0;padding:15px;"
    "border-radius:8px;margin:20px auto;max-width:400px}"
    ".card h3{color:#E8A838;margin-top:0;font-size:1.05rem}"
)

def _page_nav():
    # Ping /config-pause so LAN :8080 prioritizes HTTP while you use these pages.
    return (
        '<div class="nav">'
        '<a href="/">Setup</a>'
        '<a href="/page/airports">Airports</a>'
        '<a href="/page/weather">Weather</a>'
        '<a href="/page/help">Help</a>'
        '<a href="/page/update">Update</a>'
        "</div>"
        "<script>try{fetch('/config-pause',{method:'POST',headers:{'Content-Type':'application/json'},"
        "body:'{}'});}catch(e){}</script>"
    )

# Generate HTML for setup page (same options as app)
def get_html_setup_page():
    html = """<!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>MetarMap Setup</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>""" + _PAGE_CSS + """</style>
        <script>
            function toggleMatrix() {
                var d = document.getElementById('display_type').value;
                document.getElementById('led_matrix_settings').style.display = (d === 'LED_MATRIX') ? 'block' : 'none';
            }
            function scrollSpeedToDelay(v) { return Math.round((0.2 - (v - 1) * 0.17 / 9) * 1000) / 1000; }
            function updateScrollLabel() {
                var v = parseInt(document.getElementById('scroll_speed_slider').value, 10);
                document.getElementById('scroll_speed_val').innerText = v + ' (1=slow, 10=fast)';
                document.getElementById('scroll_speed').value = scrollSpeedToDelay(v);
            }
            function numFrom(v) {
                if (v === null || v === undefined) return NaN;
                if (typeof v === 'number' && !isNaN(v)) return v;
                var x = parseFloat(String(v).replace(',', '.'));
                return isNaN(x) ? NaN : x;
            }
            function setInputNum(id, v, asInt) {
                var n = numFrom(v);
                if (isNaN(n)) return;
                var el = document.getElementById(id);
                if (!el) return;
                el.value = asInt ? String(Math.round(n)) : String(n);
            }
            function setCheckbox(id, v) {
                var el = document.getElementById(id);
                if (!el) return;
                if (typeof v === 'boolean') { el.checked = v; return; }
                if (v === 1 || v === '1' || v === 'true' || v === 'True') { el.checked = true; return; }
                if (v === 0 || v === '0' || v === 'false' || v === 'False') { el.checked = false; return; }
                el.checked = !!v;
            }
            function applyConfig(c) {
                if (!c) return;
                if (c.ssid) document.getElementById('ssid').value = c.ssid;
                if (c.ssid2) document.getElementById('ssid2').value = c.ssid2;
                if (c.display_type) document.getElementById('display_type').value = c.display_type;
                setInputNum('led_matrix_pin', c.led_matrix_pin, true);
                setInputNum('led_pin', c.led_pin, true);
                setInputNum('min_brightness', c.min_brightness, true);
                setInputNum('max_brightness', c.max_brightness, true);
                setInputNum('batch_size', c.batch_size, true);
                setInputNum('num_leds', c.num_leds, true);
                if (c.physical_led_count !== undefined && c.physical_led_count !== null && c.physical_led_count !== '')
                    setInputNum('physical_led_count', c.physical_led_count, true);
                setInputNum('cycle_delay', c.cycle_delay, true);
                setInputNum('scroll_pause_before', c.scroll_pause_before, false);
                setCheckbox('matrix_only', c.matrix_only);
                setCheckbox('skip_matrix_category_scroll', c.matrix_scroll_category === false);
                if (c.matrix_wiring) document.getElementById('matrix_wiring').value = c.matrix_wiring;
                if (c.scroll_speed != null) {
                    var delay = numFrom(c.scroll_speed);
                    if (!isNaN(delay)) {
                        var slider = Math.round(1 + (0.2 - delay) * 9 / 0.17);
                        slider = Math.max(1, Math.min(10, slider));
                        document.getElementById('scroll_speed_slider').value = slider;
                        document.getElementById('scroll_speed').value = scrollSpeedToDelay(slider);
                        updateScrollLabel();
                    }
                }
                setInputNum('timezone_offset_hours', c.timezone_offset_hours, false);
                setCheckbox('timezone_auto', c.timezone_auto !== false);
                setCheckbox('sleep_enabled', c.sleep_enabled);
                setInputNum('sleep_at_hour', c.sleep_at_hour, true);
                setInputNum('sleep_at_minute', c.sleep_at_minute, true);
                setInputNum('wake_at_hour', c.wake_at_hour, true);
                setInputNum('wake_at_minute', c.wake_at_minute, true);
                setCheckbox('sleep_matrix', c.sleep_matrix);
                setCheckbox('sleep_leds', c.sleep_leds);
                setCheckbox('sleep_oled', c.sleep_oled);
                setCheckbox('weekend_mode_enabled', c.weekend_mode_enabled);
                function setWd(id, v) {
                    var el = document.getElementById(id);
                    if (el) el.value = String(Math.max(0, Math.min(6, parseInt(v, 10) || 0)));
                }
                setWd('weekend_off_weekday', c.weekend_off_weekday);
                setInputNum('weekend_off_hour', c.weekend_off_hour, true);
                setInputNum('weekend_off_minute', c.weekend_off_minute, true);
                setWd('weekend_on_weekday', c.weekend_on_weekday);
                setInputNum('weekend_on_hour', c.weekend_on_hour, true);
                setInputNum('weekend_on_minute', c.weekend_on_minute, true);
                toggleMatrix();
            }
            window.onload = function() {
                toggleMatrix();
                updateScrollLabel();
                var msg = document.getElementById('config_load_msg');
                fetch('/config').then(function(r) {
                    if (!r.ok) throw new Error('bad status');
                    return r.json();
                }).then(function(c) {
                    applyConfig(c);
                    if (msg) msg.textContent = '';
                }).catch(function() {
                    if (msg) msg.textContent = 'Could not load saved settings from MetarMap. You can still edit and save.';
                });
            };
        </script>
    </head>
    <body>
        <h1>MetarMap Setup</h1>
        """ + _page_nav() + """
        <div class="info-box">
            <p><strong>MetarMap setup Wi-Fi (connect your phone here):</strong> SSID <strong>""" + AP_SSID + """</strong> &mdash; password <strong>""" + AP_PASSWORD + """</strong>.</p>
            <p><strong>Same settings as the app.</strong> The fields below are your <em>home router</em> Wi-Fi for the Pico to join, not the AP password above. Leave WiFi blank to update display/brightness. Fill WiFi + tap Save &amp; Restart to set network and reboot.</p>
            <p><strong>IP:</strong> 192.168.4.1 &nbsp;|&nbsp; After home Wi-Fi, use the Android app <strong>Find MetarMap</strong> button to locate the Pico.</p>
        <p id="config_load_msg" class="note" style="color:#E8A838;margin-top:8px"></p>
        </div>
        <form action="/configure" method="post" novalidate>
            <div class="config-section">
                <div class="section-title">Home Wi-Fi (optional)</div>
                <div class="form-group">
                    <label for="ssid">Router network name (SSID)</label>
                    <input type="text" id="ssid" name="ssid" placeholder="Your home/office router (not """ + AP_SSID + """)">
                    <div class="note">The network MetarMap should join after setup, not the MetarMap AP password.</div>
                </div>
                <div class="form-group">
                    <label for="password">Router Wi-Fi password</label>
                    <input type="password" id="password" name="password" placeholder="Router password (not """ + AP_PASSWORD + """ unless that is your router password)">
                    <div class="note">Password for your router above, not the setup AP password (unless they match by coincidence).</div>
                </div>
                <div class="form-group">
                    <label for="ssid2">Fallback router SSID (optional)</label>
                    <input type="text" id="ssid2" name="ssid2" placeholder="Second network (e.g. phone hotspot / Guest)">
                    <div class="note">If the primary network fails (~15s), MetarMap tries this one before opening setup AP. Leave blank to clear.</div>
                </div>
                <div class="form-group">
                    <label for="password2">Fallback Wi-Fi password</label>
                    <input type="password" id="password2" name="password2" placeholder="Password for fallback network">
                </div>
            </div>
            <div class="config-section">
                <div class="section-title">Display</div>
                <div class="form-group">
                    <label for="display_type">Display type</label>
                    <select id="display_type" name="display_type" onchange="toggleMatrix()">
                        <option value="OLED">OLED (128x64)</option>
                        <option value="LED_MATRIX">LED Matrix (8x32)</option>
                        <option value="NONE">No display (strip only)</option>
                    </select>
                </div>
                <div class="form-group">
                    <label for="led_pin">Main METAR strip data pin (0-28)</label>
                    <input type="number" id="led_pin" name="led_pin" min="0" max="28" value="0">
                    <div class="note">GPIO for the WS2812 airport strip (default 0). Separate from the matrix data pin below.</div>
                </div>
                <div id="led_matrix_settings" style="display:none">
                    <div class="form-group">
                        <label for="matrix_wiring">Matrix layout</label>
                        <select id="matrix_wiring" name="matrix_wiring">
                            <option value="ROW_MAJOR">Row major</option>
                            <option value="COLUMN_MAJOR">Column major</option>
                            <option value="SNAKE_ROW">Snake row</option>
                            <option value="SNAKE_COLUMN">Snake column</option>
                        </select>
                        <div class="note">Change if text looks wrong</div>
                    </div>
                    <div class="form-group">
                        <label for="led_matrix_pin">Matrix data pin (0-28)</label>
                        <input type="number" id="led_matrix_pin" name="led_matrix_pin" min="0" max="28" value="1">
                    </div>
                    <div class="form-group">
                        <label><input type="checkbox" id="skip_matrix_category_scroll" name="skip_matrix_category_scroll" value="on"> METAR text only (skip scrolling ICAO and flight category)</label>
                        <div class="note">Unchecked (default): scroll e.g. KORD=VFR, then the METAR. Checked: scroll METAR only (flight category still shown in text color).</div>
                    </div>
                </div>
                <div class="form-group">
                    <label>Brightness (0-255). With LDR: range. No LDR: set Min = Max for static.</label>
                    <div style="display:flex;gap:10px">
                        <input type="number" id="min_brightness" name="min_brightness" min="0" max="255" value="2" placeholder="Min" style="width:50%">
                        <input type="number" id="max_brightness" name="max_brightness" min="0" max="255" value="15" placeholder="Max" style="width:50%">
                    </div>
                </div>
                <div class="form-group">
                    <label for="batch_size">Batch size (1-20)</label>
                    <input type="number" id="batch_size" name="batch_size" min="1" max="20" value="3">
                    <div class="note">How many airports to fetch per API batch - not strip length.</div>
                </div>
                <div class="form-group">
                    <label for="num_leds">Airport LEDs on main strip (num_leds, 1-480)</label>
                    <input type="number" id="num_leds" name="num_leds" min="1" max="480" value="256">
                    <div class="note">Only the first <strong>num_leds</strong> positions can show METAR colors; the rest of the chain is forced off. Example: <strong>49</strong> airports -> use 49 here.</div>
                </div>
                <div class="form-group">
                    <label for="physical_led_count">Physical total on main strip (optional)</label>
                    <input type="number" id="physical_led_count" name="physical_led_count" min="1" max="480" value="">
                    <div class="note">If this is blank, firmware uses <strong>max(num_leds, 256)</strong> so an 8x32 chain is fully clocked (no duplicate ghost block). If your chain is longer than 256, enter the real total here.</div>
                </div>
                <div class="form-group">
                    <label for="cycle_delay">Seconds between refreshes (5-1800)</label>
                    <input type="number" id="cycle_delay" name="cycle_delay" min="5" max="1800" value="10">
                </div>
                <div class="form-group">
                    <label>Scroll speed: <span id="scroll_speed_val">5 (1=slow, 10=fast)</span></label>
                    <input type="range" id="scroll_speed_slider" min="1" max="10" value="5" oninput="updateScrollLabel()">
                    <input type="hidden" id="scroll_speed" name="scroll_speed" value="0.08">
                </div>
                <div class="form-group">
                    <label for="scroll_pause_before">Pause before scroll (0-2 sec)</label>
                    <input type="number" id="scroll_pause_before" name="scroll_pause_before" min="0" max="2" step="0.1" value="0.75">
                </div>
                <div class="form-group">
                    <label><input type="checkbox" id="matrix_only" name="matrix_only" value="on"> Strip: flight colors only (no rain/snow effects)</label>
                </div>
            </div>
            <div class="config-section">
                <div class="section-title">Display sleep schedule</div>
                <input type="hidden" name="timezone_auto" value="0">
                <div class="form-group">
                    <label><input type="checkbox" id="timezone_auto" name="timezone_auto" value="1" checked> Auto timezone / DST from location</label>
                    <div class="note">Uses internet IP location after NTP (UTC). Offset updates about every 12 hours so daylight saving is applied automatically. Uncheck to set a fixed UTC offset below.</div>
                </div>
                <div class="form-group">
                    <label for="timezone_offset_hours">Manual UTC offset (hours, only if auto is off)</label>
                    <input type="text" id="timezone_offset_hours" name="timezone_offset_hours" value="0" maxlength="6" inputmode="text" autocorrect="off" autocomplete="off" spellcheck="false" placeholder="-6">
                    <div class="note">e.g. -5 Eastern, -6 Central. Ignored while Auto is on (last auto value is still shown).</div>
                </div>
                <input type="hidden" name="sleep_enabled" value="0">
                <div class="form-group">
                    <label><input type="checkbox" name="sleep_enabled" value="1" id="sleep_enabled"> Enable sleep schedule (off/dim during night hours)</label>
                </div>
                <div class="form-group">
                    <label>Sleep time (local)</label>
                    <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center">
                        <span>H <input type="number" id="sleep_at_hour" name="sleep_at_hour" min="0" max="23" value="22" style="width:64px"></span>
                        <span>M <input type="number" id="sleep_at_minute" name="sleep_at_minute" min="0" max="59" value="0" style="width:64px"></span>
                    </div>
                </div>
                <div class="form-group">
                    <label>Wake time (local)</label>
                    <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center">
                        <span>H <input type="number" id="wake_at_hour" name="wake_at_hour" min="0" max="23" value="6" style="width:64px"></span>
                        <span>M <input type="number" id="wake_at_minute" name="wake_at_minute" min="0" max="59" value="0" style="width:64px"></span>
                    </div>
                </div>
                <div class="form-group">
                    <div class="note" style="margin-bottom:8px">During sleep, include (checked = turn off or dim that display):</div>
                    <input type="hidden" name="sleep_matrix" value="0">
                    <label><input type="checkbox" name="sleep_matrix" value="1" id="sleep_matrix"> LED matrix</label><br>
                    <input type="hidden" name="sleep_leds" value="0">
                    <label><input type="checkbox" name="sleep_leds" value="1" id="sleep_leds"> METAR strip LEDs</label><br>
                    <input type="hidden" name="sleep_oled" value="0">
                    <label><input type="checkbox" name="sleep_oled" value="1" id="sleep_oled"> OLED</label>
                </div>
                <div class="form-group">
                    <input type="hidden" name="weekend_mode_enabled" value="0">
                    <label><input type="checkbox" name="weekend_mode_enabled" value="1" id="weekend_mode_enabled"> Weekend / long off block (adds to daily sleep above)</label>
                    <div class="note">Uses the same timezone offset. Weekday: 0=Monday … 6=Sunday. The block may wrap across the week (example: off Friday 18:00, on Monday 06:00).</div>
                </div>
                <div class="form-group">
                    <label>Long off — start (weekday + local time)</label>
                    <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center">
                        <select id="weekend_off_weekday" name="weekend_off_weekday" style="width:auto;min-width:120px">
                            <option value="0">Monday</option>
                            <option value="1">Tuesday</option>
                            <option value="2">Wednesday</option>
                            <option value="3">Thursday</option>
                            <option value="4" selected>Friday</option>
                            <option value="5">Saturday</option>
                            <option value="6">Sunday</option>
                        </select>
                        <span>H <input type="number" id="weekend_off_hour" name="weekend_off_hour" min="0" max="23" value="18" style="width:64px"></span>
                        <span>M <input type="number" id="weekend_off_minute" name="weekend_off_minute" min="0" max="59" value="0" style="width:64px"></span>
                    </div>
                </div>
                <div class="form-group">
                    <label>Long off — end (weekday + local time)</label>
                    <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center">
                        <select id="weekend_on_weekday" name="weekend_on_weekday" style="width:auto;min-width:120px">
                            <option value="0" selected>Monday</option>
                            <option value="1">Tuesday</option>
                            <option value="2">Wednesday</option>
                            <option value="3">Thursday</option>
                            <option value="4">Friday</option>
                            <option value="5">Saturday</option>
                            <option value="6">Sunday</option>
                        </select>
                        <span>H <input type="number" id="weekend_on_hour" name="weekend_on_hour" min="0" max="23" value="6" style="width:64px"></span>
                        <span>M <input type="number" id="weekend_on_minute" name="weekend_on_minute" min="0" max="59" value="0" style="width:64px"></span>
                    </div>
                </div>
            </div>
            <button type="submit" class="btn">Save &amp; Restart</button>
        </form>
        <p class="note" style="margin-top:20px">Leave WiFi blank and tap Save &amp; Restart to apply display settings only (device will reboot to apply).</p>
    </body>
    </html>
    """
    return html

# Generate HTML for success page
def get_html_success_page(ssid, display_type, led_matrix_brightness, led_matrix_pin, test_success, ip_address=None):
    if test_success:
        status_html = """
        <h2 style="color: green;">Success!</h2>
        <p>Successfully connected to WiFi network: <strong>""" + ssid + """</strong></p>
        <p>IP address: <strong>""" + (ip_address or "") + """</strong></p>
        """
    else:
        status_html = """
        <h2 style="color: orange;">Configuration Saved</h2>
        <p>WiFi credentials saved for: <strong>""" + ssid + """</strong></p>
        <p>However, we could not establish a connection during testing.</p>
        <p>The device will restart and try to connect.</p>
        """
    display_info = ""
    if display_type == "LED_MATRIX":
        display_info = """
        <p>Display Type: <strong>LED Matrix (8x32)</strong></p>
        <p>LED Matrix Brightness: <strong>""" + str(led_matrix_brightness) + """</strong></p>
        <p>LED Matrix GPIO Pin: <strong>""" + str(led_matrix_pin) + """</strong></p>
        """
    elif display_type == "OLED":
        display_info = "<p>Display Type: <strong>OLED Display (128x64)</strong></p>"
    else:
        display_info = "<p>Display Type: <strong>No Display (LED strip only)</strong></p>"
    html = """<!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>MetarMap Setup Complete</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>""" + _PAGE_CSS + """</style>
    </head>
    <body>
        <h1>MetarMap Setup</h1>
        """ + status_html + """
        <div class="success-box">
            <p><strong>Configuration Summary:</strong></p>
            <p>WiFi Network: <strong>""" + ssid + """</strong></p>
            """ + display_info + """
        </div>
        <div class="card">
            <p><strong>Important:</strong></p>
            <p>You will be disconnected from the MetarMap-Setup network.</p>
            <p>Reconnect to your WiFi network: <strong>""" + ssid + """</strong>, then use the app <strong>Find MetarMap</strong> button.</p>
        </div>
        <p class="note">The device will restart in 10 seconds...</p>
    </body>
    </html>
    """
    return html

# Page shown after display-only save (optionally rebooting)
def get_html_display_saved_page(success, message):
    html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>MetarMap</title><style>" + _PAGE_CSS + "</style></head><body>"
        "<h1>" + ("Settings saved" if success else "Error") + "</h1>"
        "<p>" + message + "</p>"
        '<p><a href="/">Back to setup</a></p>'
        "</body></html>"
    )
    return html

# Airports page: list + fetch/save (same as app Airports tab)
def get_html_airports_page():
    html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>MetarMap Airports</title><style>" + _PAGE_CSS +
        "textarea{height:220px}</style></head><body>"
        "<h1>Airports</h1>" + _page_nav() +
        '<p class="note">One airport code per line (3-4 letters/digits, e.g. KORD, LAX, 0A0). '
        "Order = LED order. Use empty line or SKIP for a blank slot.</p>"
        '<button type="button" class="btn" onclick="fetchList()">Fetch from MetarMap</button>'
        '<form id="f" onsubmit="return saveList(event)">'
        '<label for="list">Airport list</label>'
        '<textarea id="list" name="list" placeholder="Fetch or type one code per line"></textarea>'
        '<button type="submit" class="btn">Save to MetarMap</button>'
        "</form><div id=\"msg\"></div><script>"
        "function fetchList(){ var m=document.getElementById('msg'); m.textContent='Loading...';"
        "fetch('/airports').then(function(r){return r.text();}).then(function(t){"
        "document.getElementById('list').value=t.trim(); m.textContent='Loaded.';"
        "}).catch(function(){ m.textContent='Fetch failed. Connect to MetarMap WiFi.'; });}"
        "function saveList(e){ e.preventDefault();"
        "var m=document.getElementById('msg'); m.textContent='Saving...';"
        "var body=document.getElementById('list').value.replace(/\\r/g,'').trim();"
        "fetch('/airports',{method:'POST',body:body,headers:{'Content-Type':'text/plain'}})"
        ".then(function(r){return r.json();}).then(function(j){"
        "if(j.success){ m.textContent='Saved. Rebooting...'; fetch('/reboot',{method:'POST'}).catch(function(){}); }"
        "else m.textContent=j.message || 'Failed';"
        "}).catch(function(){ m.textContent='Save failed. Connect to MetarMap WiFi.'; });"
        "return false;}"
        "</script></body></html>"
    )
    return html

# Weather page: toggles per code (same as app Weather tab)
def get_html_weather_page():
    # Embed toggles in the HTML — a follow-up fetch('/config') often fails on the
    # single-connection :8080 server while the browser still holds the page socket.
    codes_js = json.dumps(WX_TAGS)
    we = dict(DEFAULT_WEATHER_ENABLED)
    try:
        if CONFIG_FILE in os.listdir():
            with open(CONFIG_FILE, "r") as f:
                cfg = json.load(f)
            raw = cfg.get("weather_enabled", {})
            if isinstance(raw, dict):
                we = {str(k): bool(v) for k, v in raw.items()}
                for code in WX_TAGS:
                    if code not in we:
                        we[code] = True
    except Exception:
        pass
    we_js = json.dumps(we)
    html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>MetarMap Weather</title><style>" + _PAGE_CSS + "</style></head><body>"
        "<h1>Weather conditions</h1>" + _page_nav() +
        '<p class="note">ON = this condition can light the LEDs. OFF = effect disabled.</p>'
        '<div id="toggles"></div>'
        '<button type="button" class="btn" onclick="saveWeather()">Save</button>'
        '<div id="msg"></div><script>'
        "var WX_TAGS = " + codes_js + ";"
        "var we = " + we_js + ";"
        "function render(){"
        "var html = '';"
        "WX_TAGS.forEach(function(code){"
        "var checked = we[code] !== false ? 'checked' : '';"
        "html += '<div class=\"row\"><label>'+code+'</label>"
        "<input type=\"checkbox\" id=\"w_'+code+'\" '+checked+'></div>';"
        "});"
        "document.getElementById('toggles').innerHTML = html;"
        "}"
        "function saveWeather(){"
        "var out = {}; WX_TAGS.forEach(function(c){ var el=document.getElementById('w_'+c); out[c] = !!(el && el.checked); });"
        "document.getElementById('msg').textContent = 'Saving...';"
        "fetch('/update-config',{method:'POST',headers:{'Content-Type':'application/json'},"
        "body:JSON.stringify({weather_enabled:out,reboot:true})})"
        ".then(function(r){return r.json();}).then(function(j){"
        "document.getElementById('msg').textContent = j.success ? 'Saved. Rebooting...' : (j.message || 'Failed');"
        "}).catch(function(){ document.getElementById('msg').textContent = 'Save failed.'; });}"
        "render();</script></body></html>"
    )
    return html

# Help page: keep aligned with app Help tab (controllers, dual Wi-Fi, auto-fetch)
def get_html_help_page():
    html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>MetarMap Help</title><style>" + _PAGE_CSS + "</style></head><body>"
        "<h1>Help &amp; Instructions</h1>" + _page_nav() +
        '<div class="card"><h3>Quick start</h3>'
        "<p>1. Join MetarMap setup Wi-Fi: SSID <strong>" + AP_SSID +
        "</strong>, password <strong>" + AP_PASSWORD + "</strong>.</p>"
        "<p>2. Setup: enter primary <em>home router</em> name/password (not the AP password). "
        "Optional fallback SSID/password for a second network. Then Save &amp; Restart.</p>"
        "<p>3. Put the phone back on home Wi-Fi and tap <strong>Find MetarMap</strong> in the Android app.</p>"
        "<p>4. Airports: add codes (e.g. KORD, LAX), Save to MetarMap. Done.</p></div>"
        '<div class="card"><h3>What is a MetarMap?</h3>'
        "<p>MetarMap fetches aviation weather (METAR) and shows flight categories "
        "(VFR/MVFR/IFR/LIFR) on an LED strip, with optional matrix or OLED. "
        "Past-24h and next-24h packs can play on the strip from the app or button.</p></div>"
        '<div class="card"><h3>This controller (Raspberry Pi Pico W)</h3>'
        "<p>You are on the <strong>Pico W</strong> build (<code>pico</code>). "
        "The same Android app also works with Seeed XIAO ESP32S3 (<code>pico_s3</code>).</p>"
        "<p><b>Typical GPIO:</b> strip 0, matrix 1, OLED I2C 16/17, setup button 15, "
        "optional PIR often 20. S3 silk differs (strip D8/GPIO&nbsp;7, button D1/GPIO&nbsp;2).</p>"
        "<p>OTA channel: <strong>MarksMetarMaps</strong> (S3 uses MarksMetarMapsESP32S3).</p></div>"
        '<div class="card"><h3>Find MetarMap (app)</h3>'
        "<p>On MetarMap-Setup or home Wi-Fi, tap <strong>Find MetarMap</strong>. It looks for "
        "<code>/status</code> and fills in the address. Setup AP: 192.168.4.1. "
        "Home LAN uses port <strong>8080</strong>.</p></div>"
        '<div class="card"><h3>Setup (WiFi / display)</h3>'
        "<p>Router fields are for the board to join the internet — not the password for "
        "<strong>" + AP_SSID + "</strong>.</p>"
        "<p><b>Fallback Wi-Fi:</b> optional second network. Boot tries primary (~15&nbsp;s), "
        "then fallback, then setup AP.</p>"
        "<p><b>Auto-fetch past/future:</b> Weather tab (and WiFi Config). Off skips startup/hourly "
        "24h packs; Play/Refresh still work.</p></div>"
        '<div class="card"><h3>Firmware updates</h3>'
        "<p>Checks online at boot but does <strong>not</strong> install alone. "
        "Use the app, <code>http://&lt;ip&gt;:8080</code>, or the physical button.</p></div>"
        '<div class="card"><h3>Physical button (Pico GPIO 15)</h3>'
        "<p>Boot hold ~3&nbsp;s → force setup AP. While running: tap → OTA; hold → PAST; longer hold → FUTURE.</p></div>"
        '<div class="card"><h3>Airports</h3>'
        "<p>One code per line. Order = LED order. Empty line or SKIP = blank slot.</p></div>"
        '<div class="card"><h3>Weather</h3>'
        "<p>Each code toggles LED effects. Save applies (with or without reboot).</p></div>"
        '<div class="card"><h3>Troubleshooting</h3>'
        "<p><b>Can't connect:</b> Join MetarMap-Setup (password " + AP_PASSWORD +
        ") and use 192.168.4.1, or Find MetarMap on home Wi-Fi.</p>"
        "<p><b>Stuck in setup after power fail:</b> With saved credentials and nobody on the setup "
        "network, MetarMap reboots after about 8 minutes to retry Wi-Fi.</p>"
        "<p><b>NO DATA AFTER 180 SEC:</b> Check WiFi and internet.</p></div>"
        "</body></html>"
    )
    return html

def get_html_update_page():
    html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>MetarMap Update</title><style>" + _PAGE_CSS + "</style></head><body>"
        "<h1>MetarMap firmware update</h1>" + _page_nav() +
        '<div class="card">'
        "<p id=\"fwver\">Controller firmware: (see Update on home Wi‑Fi :8080) (" + BOARD_ID + ")</p>"
        "<p><b>Not automatic:</b> Updates are only detected at boot; nothing installs until you start it.</p>"
        "<p>When MetarMap is on home Wi-Fi, open <code>http://&lt;pico-ip&gt;:8080</code> or use the app. "
        "The device must have internet to download.</p>"
        "<p>From this page (AP mode): Install only works if the Pico already has internet.</p>"
        '<form method="post" action="/start-update"><button type="submit">Install update now</button></form>'
        "</div></body></html>"
    )
    return html

# Generate HTML for error page
def get_html_error_page(message):
    html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>MetarMap Setup Error</title><style>" + _PAGE_CSS + "</style></head><body>"
        "<h1>Setup Error</h1>"
        '<div class="error-box"><p>' + message + "</p></div>"
        '<p><a href="/">Go back to setup page</a></p>'
        "</body></html>"
    )
    return html

def run_server(force_ap=False):
    ap_if = create_ap()
    if not ap_if:
        print("Failed to set up access point")
        return
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(('0.0.0.0', 80))
        s.listen(5)
        print("Server started on port 80. Connect to", AP_SSID, "and visit 192.168.4.1")
    except Exception as e:
        print("Error starting server:", e)
        set_leds(15, 0, 0)
        return

    saved_ssid = _saved_sta_ssid()
    allow_idle_reboot = (not force_ap) and bool(saved_ssid) and AP_IDLE_REBOOT_S > 0
    idle_deadline = None
    if allow_idle_reboot:
        idle_deadline = _bump_ap_idle_deadline_ms(AP_IDLE_REBOOT_S)
        print(
            "AP idle reboot: %ds with no setup client — then retry WiFi '%s'"
            % (AP_IDLE_REBOOT_S, saved_ssid)
        )
    elif force_ap:
        print("AP idle reboot off (forced AP / setup button)")
    else:
        print("AP idle reboot off (no saved router SSID — stay in setup until configured)")

    try:
        s.settimeout(AP_ACCEPT_TIMEOUT_S)
    except Exception:
        pass

    while True:
        conn = None
        try:
            try:
                conn, addr = s.accept()
            except OSError:
                # accept() timed out — check idle reboot / AP clients
                if allow_idle_reboot and idle_deadline is not None:
                    nsta = _ap_client_count(ap_if)
                    if nsta > 0:
                        idle_deadline = _bump_ap_idle_deadline_ms(AP_IDLE_REBOOT_S)
                    elif time.ticks_diff(time.ticks_ms(), idle_deadline) >= 0:
                        print(
                            "AP idle %ds — reboot to retry STA WiFi '%s'"
                            % (AP_IDLE_REBOOT_S, saved_ssid)
                        )
                        try:
                            set_leds(10, 0, 10)
                            time.sleep(1)
                            clear_leds()
                        except Exception:
                            pass
                        machine.reset()
                continue

            # HTTP activity (app/browser) — keep AP alive
            if allow_idle_reboot:
                idle_deadline = _bump_ap_idle_deadline_ms(AP_IDLE_REBOOT_S)

            print("Client connected from", addr[0])
            set_leds(0, 10, 10)
            time.sleep(0.2)
            set_leds(0, 0, 15)
            conn.settimeout(30)
            request = conn.recv(4096).decode('utf-8')
            # For POST, read full body (may be split across packets). Headers are often lowercase on phones.
            content_len = _content_length_int(request)
            if content_len is not None and request.lstrip().upper().startswith('POST'):
                try:
                    body_start = request.find('\r\n\r\n') + 4
                    if body_start >= 4:
                        body_so_far = request[body_start:] if body_start <= len(request) else ''
                        while len(body_so_far) < content_len:
                            to_read = min(1024, content_len - len(body_so_far))
                            chunk = conn.recv(to_read).decode('utf-8')
                            if not chunk:
                                break
                            body_so_far += chunk
                        body_so_far = body_so_far[:content_len]
                        request = request[:body_start] + body_so_far
                except (ValueError, IndexError):
                    pass
            # Match GET /config (Android app or any client); first line is request line e.g. "GET /config HTTP/1.1"
            first_line = request.split("\n")[0].strip() if request else ""
            if first_line.startswith("GET ") and "/config" in first_line:
                print("Handling GET /config - fetch current configuration")
                try:
                    config = {}
                    try:
                        with open(CONFIG_FILE, 'r') as f:
                            config = json.load(f)
                    except:
                        pass
                    response_config = _normalize_config_for_json_api(config)
                    response_body = json.dumps(response_config)
                    rb = response_body.encode('utf-8')
                    conn.send('HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: %d\r\n\r\n' % len(rb))
                    conn.sendall(rb)
                    we = response_config.get('weather_enabled', {})
                    on_count = sum(1 for v in we.values() if v)
                    print("Sent config (weather_enabled: %d on, %d off)" % (on_count, len(we) - on_count))
                except Exception as e:
                    print("Error reading config:", e)
                    send_json_response(conn, False, str(e))
                conn.close()
            elif first_line.startswith("GET ") and "/page/airports" in first_line:
                send_html_page(conn, get_html_airports_page())
                conn.close()
            elif first_line.startswith("GET ") and "/page/weather" in first_line:
                send_html_page(conn, get_html_weather_page())
                conn.close()
            elif first_line.startswith("GET ") and "/page/help" in first_line:
                send_html_page(conn, get_html_help_page())
                conn.close()
            elif first_line.startswith("GET ") and "/page/update" in first_line:
                send_html_page(conn, get_html_update_page())
                conn.close()
            elif first_line.startswith("POST ") and "/start-update" in first_line:
                print("Handling POST /start-update - OTA install from browser/app")
                try:
                    import updater
                    ok = updater.install_latest()
                    if ok:
                        send_json_response(conn, True, 'Installing update; device will reboot.')
                        conn.close()
                        set_leds(10, 0, 10)
                        time.sleep(2)
                        clear_leds()
                        machine.reset()
                    else:
                        send_json_response(conn, False, 'Update failed (no internet or download error). Connect Pico to WiFi and use http://<pico-ip>:8080 or the app.')
                        conn.close()
                except Exception as e:
                    print("start-update error:", e)
                    send_json_response(conn, False, 'Update error: ' + str(e))
                    conn.close()
            elif first_line.startswith("GET ") and "/airports" in first_line:
                print("Handling GET /airports - fetch airport list from Pico")
                try:
                    with open(AIRPORT_FILE, 'r') as f:
                        content = f.read()
                    conn.send('HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n')
                    conn.send('Content-Length: ' + str(len(content)) + '\r\n\r\n')
                    conn.sendall(content)
                except Exception as e:
                    print("Error reading airports file:", e)
                    conn.send('HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: 0\r\n\r\n')
                conn.close()
            elif first_line.startswith("POST ") and "/airports" in first_line:
                print("Handling POST /airports - save airport list to Pico")
                try:
                    body_start = request.find('\r\n\r\n') + 4
                    body = request[body_start:].strip() if body_start >= 4 else ''
                    lines = [line.strip().upper() for line in body.split('\n') if line.strip()]
                    with open(AIRPORT_FILE, 'w') as f:
                        f.write('\n'.join(lines))
                    print("Saved", len(lines), "airports to", AIRPORT_FILE)
                    send_json_response(conn, True, 'Saved %d airports' % len(lines))
                except Exception as e:
                    print("Error writing airports file:", e)
                    send_json_response(conn, False, str(e))
                conn.close()
            elif first_line.startswith("POST ") and "/update-config" in first_line:
                print("Handling POST /update-config - update settings only (keep SSID/password)")
                try:
                    body_start = request.find('\r\n\r\n') + 4
                    body = request[body_start:].strip() if body_start >= 4 else '{}'
                    print("Update-config body:", body)
                    updates = json.loads(body) if body else {}
                    config = {}
                    try:
                        with open(CONFIG_FILE, 'r') as f:
                            config = json.load(f)
                    except:
                        pass
                    if 'display_type' in updates:
                        config['display_type'] = str(updates['display_type'])
                    if 'ssid' in updates and updates['ssid'] is not None:
                        _s = str(updates['ssid']).strip()
                        if _s:
                            config['ssid'] = _s
                    if 'password' in updates and updates['password'] is not None:
                        _p = str(updates['password'])
                        if _p:
                            config['password'] = _p
                    if 'ssid2' in updates and updates['ssid2'] is not None:
                        _s2 = str(updates['ssid2']).strip()
                        if _s2:
                            config['ssid2'] = _s2
                            if 'password2' in updates and updates['password2'] is not None:
                                config['password2'] = str(updates['password2'])
                    elif 'password2' in updates and updates['password2'] is not None:
                        _p2 = str(updates['password2'])
                        if _p2 and str(config.get('ssid2') or '').strip():
                            config['password2'] = _p2
                    if 'led_matrix_brightness' in updates:
                        config['led_matrix_brightness'] = float(updates['led_matrix_brightness'])
                    if 'led_matrix_pin' in updates:
                        config['led_matrix_pin'] = int(updates['led_matrix_pin'])
                    if 'led_pin' in updates:
                        try:
                            config['led_pin'] = max(0, min(28, int(updates['led_pin'])))
                        except (TypeError, ValueError):
                            pass
                    if 'batch_size' in updates:
                        config['batch_size'] = max(1, min(20, int(float(updates['batch_size']))))
                    if 'num_leds' in updates:
                        try:
                            config['num_leds'] = max(1, min(480, int(float(updates['num_leds']))))
                        except (TypeError, ValueError):
                            pass
                    if 'physical_led_count' in updates:
                        try:
                            v = updates['physical_led_count']
                            if v is None or v == '':
                                config.pop('physical_led_count', None)
                            else:
                                config['physical_led_count'] = max(1, min(480, int(float(v))))
                        except (TypeError, ValueError):
                            pass
                    if 'min_brightness' in updates:
                        config['min_brightness'] = max(0, min(255, int(updates['min_brightness'])))
                    if 'max_brightness' in updates:
                        config['max_brightness'] = max(0, min(255, int(updates['max_brightness'])))
                    if 'matrix_only' in updates:
                        mo = updates['matrix_only']
                        config['matrix_only'] = mo.lower() in ('true', '1', 'yes') if isinstance(mo, str) else bool(mo)
                    if 'neighbor_wx_flash' in updates:
                        nwf = updates['neighbor_wx_flash']
                        config['neighbor_wx_flash'] = (
                            nwf.lower() in ('true', '1', 'yes', 'on') if isinstance(nwf, str) else bool(nwf)
                        )
                    if 'fetch_past_future' in updates:
                        fpf = updates['fetch_past_future']
                        config['fetch_past_future'] = (
                            fpf.lower() in ('true', '1', 'yes', 'on') if isinstance(fpf, str) else bool(fpf)
                        )
                    if 'matrix_scroll_category' in updates:
                        msc = updates['matrix_scroll_category']
                        config['matrix_scroll_category'] = msc.lower() in ('true', '1', 'yes', 'on') if isinstance(msc, str) else bool(msc)
                    if 'scroll_speed' in updates:
                        try:
                            config['scroll_speed'] = max(0.03, min(0.2, float(updates['scroll_speed'])))
                        except (TypeError, ValueError):
                            pass
                    if 'matrix_wiring' in updates:
                        mw = str(updates['matrix_wiring']).upper()
                        if mw in VALID_MATRIX_WIRING:
                            config['matrix_wiring'] = mw
                    if 'scroll_pause_before' in updates:
                        try:
                            config['scroll_pause_before'] = max(0, min(2, float(updates['scroll_pause_before'])))
                        except (TypeError, ValueError):
                            pass
                    if 'cycle_delay' in updates:
                        try:
                            config['cycle_delay'] = max(5, min(1800, int(float(updates['cycle_delay']))))
                        except (TypeError, ValueError):
                            pass
                    if 'sleep_enabled' in updates:
                        config['sleep_enabled'] = bool(updates['sleep_enabled'])
                    if 'sleep_at_hour' in updates:
                        config['sleep_at_hour'] = max(0, min(23, int(updates['sleep_at_hour'])))
                    if 'sleep_at_minute' in updates:
                        config['sleep_at_minute'] = max(0, min(59, int(updates['sleep_at_minute'])))
                    if 'wake_at_hour' in updates:
                        config['wake_at_hour'] = max(0, min(23, int(updates['wake_at_hour'])))
                    if 'wake_at_minute' in updates:
                        config['wake_at_minute'] = max(0, min(59, int(updates['wake_at_minute'])))
                    if 'sleep_matrix' in updates:
                        config['sleep_matrix'] = bool(updates['sleep_matrix'])
                    if 'sleep_leds' in updates:
                        config['sleep_leds'] = bool(updates['sleep_leds'])
                    if 'sleep_oled' in updates:
                        config['sleep_oled'] = bool(updates['sleep_oled'])
                    if 'timezone_offset_hours' in updates:
                        try:
                            config['timezone_offset_hours'] = max(-12, min(14, float(updates['timezone_offset_hours'])))
                        except (TypeError, ValueError):
                            pass
                    if 'timezone_auto' in updates:
                        ta = updates['timezone_auto']
                        config['timezone_auto'] = (
                            ta.lower() in ('true', '1', 'yes', 'on') if isinstance(ta, str) else bool(ta)
                        )
                    if 'weekend_mode_enabled' in updates:
                        config['weekend_mode_enabled'] = bool(updates['weekend_mode_enabled'])
                    if 'weekend_off_weekday' in updates:
                        try:
                            config['weekend_off_weekday'] = max(0, min(6, int(updates['weekend_off_weekday'])))
                        except (TypeError, ValueError):
                            pass
                    if 'weekend_off_hour' in updates:
                        try:
                            config['weekend_off_hour'] = max(0, min(23, int(updates['weekend_off_hour'])))
                        except (TypeError, ValueError):
                            pass
                    if 'weekend_off_minute' in updates:
                        try:
                            config['weekend_off_minute'] = max(0, min(59, int(updates['weekend_off_minute'])))
                        except (TypeError, ValueError):
                            pass
                    if 'weekend_on_weekday' in updates:
                        try:
                            config['weekend_on_weekday'] = max(0, min(6, int(updates['weekend_on_weekday'])))
                        except (TypeError, ValueError):
                            pass
                    if 'weekend_on_hour' in updates:
                        try:
                            config['weekend_on_hour'] = max(0, min(23, int(updates['weekend_on_hour'])))
                        except (TypeError, ValueError):
                            pass
                    if 'weekend_on_minute' in updates:
                        try:
                            config['weekend_on_minute'] = max(0, min(59, int(updates['weekend_on_minute'])))
                        except (TypeError, ValueError):
                            pass
                    if 'weather_enabled' in updates:
                        we = updates['weather_enabled']
                        if isinstance(we, dict):
                            config['weather_enabled'] = {str(k): bool(v) for k, v in we.items()}
                            for code in WX_TAGS:
                                if code not in config['weather_enabled']:
                                    config['weather_enabled'][code] = True
                            on_count = sum(1 for v in config['weather_enabled'].values() if v)
                            print("Updated weather_enabled: %d on, %d off" % (on_count, len(config['weather_enabled']) - on_count))
                    with open(CONFIG_FILE, 'w') as f:
                        json.dump(config, f)
                    print("Config saved to", CONFIG_FILE)
                    # Check if reboot is requested (default True for backward compatibility)
                    do_reboot = updates.get('reboot', True)
                    if isinstance(do_reboot, str):
                        do_reboot = do_reboot.lower() in ('true', '1', 'yes')
                    if do_reboot:
                        send_json_response(conn, True, 'Settings updated, rebooting')
                        conn.close()
                        set_leds(10, 0, 10)
                        time.sleep(2)
                        clear_leds()
                        machine.reset()
                    else:
                        send_json_response(conn, True, 'Settings saved (no reboot)')
                        conn.close()
                except Exception as e:
                    print("Error updating config:", e)
                    send_json_response(conn, False, str(e))
                conn.close()
            elif first_line.startswith("POST ") and "/configure-wifi" in first_line:
                print("Handling Android app request to /configure-wifi")
                save_success = False
                test_success = False
                do_reboot = False
                ssid, password, display_type, led_matrix_brightness, led_matrix_pin, min_brightness, max_brightness, batch_size, weather_enabled, matrix_only, matrix_scroll_category, scroll_speed, matrix_wiring, scroll_pause_before, cycle_delay, num_leds, led_pin, sleep_schedule = parse_request_data(request)
                _plc = optional_physical_led_count_from_request(request)
                ssid2, password2 = parse_alt_wifi_from_request(request)
                if ssid and password:
                    print("Received credentials - SSID:", ssid, "Display:", display_type, "Batch size:", batch_size, "Strip GPIO:", led_pin, "Strip LEDs:", num_leds, "Physical count:", _plc, "Matrix only:", matrix_only, "Scroll speed:", scroll_speed, "Matrix wiring:", matrix_wiring, "Cycle delay:", cycle_delay)
                    save_success = save_wifi_config(ssid, password, display_type, led_matrix_brightness, led_matrix_pin, min_brightness, max_brightness, batch_size, weather_enabled, matrix_only, matrix_scroll_category, scroll_speed, matrix_wiring, scroll_pause_before, cycle_delay, num_leds=num_leds, led_pin=led_pin, physical_led_count=_plc, sleep_schedule=sleep_schedule, ssid2=ssid2, password2=password2)
                    try:
                        body_start = request.find('\r\n\r\n') + 4
                        body = request[body_start:].strip() if body_start >= 4 else '{}'
                        body_json = json.loads(body) if body else {}
                        do_reboot = body_json.get('reboot', True)
                        if isinstance(do_reboot, str):
                            do_reboot = do_reboot.lower() in ('true', '1', 'yes')
                    except:
                        do_reboot = True
                    # Reply to app immediately so it doesn't time out (app has ~10s read timeout; connection test can take 20s)
                    if do_reboot:
                        send_json_response(conn, success=save_success,
                            message='Config saved. Testing connection and rebooting...',
                            ip=None)
                    else:
                        send_json_response(conn, success=save_success,
                            message='Configuration saved (no reboot)',
                            ip=None)
                    conn.close()
                    # Now run connection test and reboot (app already got success)
                    if save_success:
                        test_success, ip_address = test_wifi_connection(ssid, password)
                        if test_success:
                            print("Connection test OK, IP:", ip_address)
                        else:
                            print("Connection test failed - device will try again on reboot.")
                    if save_success and do_reboot:
                        set_leds(10, 0, 10)
                        print("Configuration complete. Restarting device...")
                        time.sleep(5)
                        clear_leds()
                        machine.reset()
                else:
                    print("Failed to parse credentials")
                    send_json_response(conn, False, 'Invalid request data')
                    conn.close()
            elif first_line.startswith("POST ") and "/configure" in first_line:
                print("Handling browser request to /configure")
                ssid, password, display_type, led_matrix_brightness, led_matrix_pin, min_brightness, max_brightness, batch_size, weather_enabled, matrix_only, matrix_scroll_category, scroll_speed, matrix_wiring, scroll_pause_before, cycle_delay, num_leds, led_pin, sleep_schedule = parse_request_data(request)
                _plc2 = optional_physical_led_count_from_request(request)
                ssid2, password2 = parse_alt_wifi_from_request(request)
                if ssid and password:
                    save_success = save_wifi_config(ssid, password, display_type, led_matrix_brightness, led_matrix_pin, min_brightness, max_brightness, batch_size, weather_enabled, matrix_only, matrix_scroll_category, scroll_speed, matrix_wiring, scroll_pause_before, cycle_delay, num_leds=num_leds, led_pin=led_pin, physical_led_count=_plc2, sleep_schedule=sleep_schedule, ssid2=ssid2, password2=password2)
                    if save_success:
                        test_success, ip_address = test_wifi_connection(ssid, password)
                    else:
                        test_success, ip_address = False, None
                    success_page = get_html_success_page(ssid, display_type, led_matrix_brightness, led_matrix_pin, test_success, ip_address)
                    send_html_page(conn, success_page)
                    conn.close()
                    if save_success and test_success:
                        set_leds(10, 0, 10)
                        time.sleep(5)
                        clear_leds()
                        machine.reset()
                else:
                    # Display-only update (no WiFi): save settings, then reboot
                    ok = update_display_config_only(display_type, led_matrix_brightness, led_matrix_pin, min_brightness, max_brightness, batch_size, matrix_only, matrix_scroll_category, scroll_speed, matrix_wiring, scroll_pause_before, cycle_delay, num_leds=num_leds, led_pin=led_pin, physical_led_count=_plc2, sleep_schedule=sleep_schedule, ssid2=ssid2, password2=password2)
                    msg = "Settings saved. Rebooting..." if ok else "Failed to save settings."
                    page = get_html_display_saved_page(ok, msg)
                    send_html_page(conn, page)
                    conn.close()
                    if ok:
                        set_leds(10, 0, 10)
                        time.sleep(2)
                        clear_leds()
                        machine.reset()
                # conn already closed in both branches
            elif first_line.startswith("GET ") and "/status" in first_line:
                _nl = NUM_LEDS
                try:
                    if CONFIG_FILE in os.listdir():
                        with open(CONFIG_FILE, "r") as _cf:
                            _cfg = json.load(_cf)
                        _nl = int(_cfg.get("num_leds", NUM_LEDS))
                except Exception:
                    pass
                _body = json.dumps({
                    "ok": True,
                    "name": "MarksMetarMap",
                    "mode": "setup",
                    "version": "",
                    "firmware_version": "",
                    "board": BOARD_ID,
                    "update_available": False,
                    "latest_version": "",
                    "num_leds": _nl,
                }).encode("utf-8")
                conn.send("HTTP/1.1 200 OK\r\n")
                conn.send("Content-Type: application/json; charset=utf-8\r\n")
                conn.send("Content-Length: %d\r\n\r\n" % len(_body))
                conn.sendall(_body)
                conn.close()
            elif first_line.startswith("POST ") and "/reboot" in first_line:
                send_json_response(conn, True, 'Rebooting')
                conn.close()
                set_leds(10, 0, 10)
                time.sleep(2)
                clear_leds()
                machine.reset()
            else:
                send_html_page(conn, get_html_setup_page())
                conn.close()
        except Exception as e:
            print("Error handling request:", e)
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass
        time.sleep(0.1)
        gc.collect()

def start(force_ap=False):
    print("===== Starting WiFi Manager =====")
    gc.collect()
    init_strip_leds_from_wifi_config()
    set_leds(12, 12, 0, STARTUP_BRIGHTNESS)
    run_server(force_ap=force_ap)

