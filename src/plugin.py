#v.5.53
import os
import io
import sys
import time
import json
import math
import shutil
import gettext
import datetime
import threading
import zipfile
import re
from enigma import gRGB
from enigma import eTimer
from enigma import ePoint
from enigma import loadPNG
from Screens.Screen import Screen
from Components.Label import Label
from time import strftime, localtime
from enigma import ePicLoad, getDesktop
from enigma import ePoint, eSize
from Components.MenuList import MenuList
from Components.Language import language
from Screens.MessageBox import MessageBox
from Screens.InfoBar import InfoBar
from Plugins.Plugin import PluginDescriptor
from Screens.Standby import TryQuitMainloop
from Components.Pixmap import Pixmap, MovingPixmap
from Screens.VirtualKeyBoard import VirtualKeyBoard
from Components.Sources.StaticText import StaticText
from Components.Converter.ClockToText import ClockToText
from Components.MultiContent import MultiContentEntryText
from Components.ActionMap import ActionMap, HelpableActionMap
from Tools.Directories import resolveFilename, SCOPE_PLUGINS, SCOPE_LANGUAGE
from enigma import eListboxPythonMultiContent, gFont, RT_HALIGN_LEFT, RT_HALIGN_CENTER, RT_VALIGN_CENTER
from Components.config import config, configfile, ConfigSubsection, ConfigSelection, ConfigYesNo, ConfigText, getConfigListEntry
from Components.ConfigList import ConfigListScreen

config.plugins.TheWeather = ConfigSubsection()
config.plugins.TheWeather.windunit = ConfigSelection(default="kmh", choices=[("kmh", "km/h"), ("ms", "m/s")])
config.plugins.TheWeather.beaufort = ConfigYesNo(default=True)
config.plugins.TheWeather.dateformat = ConfigSelection(default="slash", choices=[("slash", "DD/MM/YY"), ("dot", "DD.MM.YY")])
config.plugins.TheWeather.refreshInterval = ConfigSelection(default="10", choices=[("10", "10 min"), ("15", "15 min"), ("30", "30 min"), ("60", "60 min")])
config.plugins.TheWeather.mainmenu = ConfigYesNo(default=True)
config.plugins.TheWeather.unitC = ConfigYesNo(default=False)
config.plugins.TheWeather.autoCycle = ConfigSelection(default="60", choices=[("0", "Off"), ("60", "1 min"), ("120", "2 min")])
MA_COUNTRIES = [("andorra", "Andorra"), ("austria", "Austria"), ("belgium", "Belgium"),
                ("bosnia-herzegovina", "Bosnia and Herzegovina"), ("bulgaria", "Bulgaria"), ("croatia", "Croatia"),
                ("cyprus", "Cyprus"), ("czechia", "Czechia"), ("denmark", "Denmark"), ("estonia", "Estonia"),
                ("finland", "Finland"), ("france", "France"), ("germany", "Germany"), ("greece", "Greece"),
                ("hungary", "Hungary"), ("iceland", "Iceland"), ("ireland", "Ireland"), ("israel", "Israel"),
                ("italy", "Italy"), ("latvia", "Latvia"), ("lithuania", "Lithuania"), ("luxembourg", "Luxembourg"),
                ("malta", "Malta"), ("moldova", "Moldova"), ("montenegro", "Montenegro"),
                ("netherlands", "Netherlands"), ("republic-of-north-macedonia", "North Macedonia"),
                ("norway", "Norway"), ("poland", "Poland"), ("portugal", "Portugal"), ("romania", "Romania"),
                ("serbia", "Serbia"), ("slovakia", "Slovakia"), ("slovenia", "Slovenia"), ("spain", "Spain"),
                ("sweden", "Sweden"), ("switzerland", "Switzerland"), ("ukraine", "Ukraine"),
                ("united-kingdom", "United Kingdom")]
config.plugins.TheWeather.maCountry = ConfigSelection(default="off", choices=[("off", "Off")] + MA_COUNTRIES)
config.plugins.TheWeather.maRegion = ConfigText(default="all")

# add Lululla
PY3 = False
if sys.version_info[0] >= 3:
    PY3 = True
    unicode = str
    from urllib.error import HTTPError, URLError
    from urllib.request import urlopen
    import urllib.request as urllib2
    import http.cookiejar as cookielib
else:
    from urllib2 import HTTPError, URLError, urlopen
    import urllib2
    import cookielib
# add Lululla end

DEG = u"\u00b0" if PY3 else u"\u00b0".encode("utf-8")

def safeStr(value):
    if value is None:
        return ""
    if not PY3 and isinstance(value, unicode):
        return value.encode("utf-8")
    return str(value)

def stripCoords(value):
    return safeStr(value).split("|", 1)[0]

def _urlQuote(text):
    
    try:
        from urllib.parse import quote
    except ImportError:
        from urllib import quote
    if not PY3 and isinstance(text, unicode):
        text = text.encode("utf-8")
    return quote(text, safe="")

def toStr(s):
    if sys.version_info[0] < 3 and isinstance(s, unicode):
        return s.encode("utf-8")
    return s

def readLines(path):
    with io.open(path, "r", encoding="utf-8", errors="ignore") as f:
        return [safeStr(l) for l in f.read().splitlines()]

def getCoordsFromEntry(value):
    parts = safeStr(value).split("|")
    if len(parts) == 3:
        try:
            return float(parts[1]), float(parts[2])
        except ValueError:
            return None, None
    return None, None

version = '5.53'
lang = language.getLanguage()
os.environ["LANGUAGE"] = lang[:2]
gettext.bindtextdomain("enigma2", resolveFilename(SCOPE_LANGUAGE))
gettext.textdomain("enigma2")
gettext.bindtextdomain("TheWeather", "%s%s" % (resolveFilename(SCOPE_PLUGINS), "Extensions/TheWeather/locale/"))

icoonpath = "Images"
SHARED_PACK = "Images"
backgroundpath = ""
backgroundAutoWeather = False
holidayBackgroundsEnabled = True
CFG_DIR = "/etc/enigma2/TheWeather"

_weatherCache = {}
_weatherFetchTime = None
_WEATHER_CACHE_TTL = 5 * 60  # 5 min
AUTO_REFRESH_SECONDS = 10 * 60  # Mainscreen relaod
COMPARE_ROTATE_SECONDS = 10

def _autoRefreshSeconds():
    try:
        return int(config.plugins.TheWeather.refreshInterval.value) * 60
    except Exception:
        return AUTO_REFRESH_SECONDS

def _unitC():
    try:
        if sz_w > 1800 and config.plugins.TheWeather.unitC.value:
            return "C"
    except Exception:
        pass
    return ""

def _weatherCacheGet(key):
    item = _weatherCache.get(key)
    if item and time.time() - item[0] < _WEATHER_CACHE_TTL:
        return item[1]
    return None

def _weatherCachePut(key, data):
    _weatherCache[key] = (time.time(), data)

def _(txt):
    t = gettext.dgettext("TheWeather", txt)
    if t == txt:
        t = gettext.gettext(txt)
    return t

def _detectCanvasWidth():
    try:
        return getDesktop(0).size().width()
    except Exception:
        return 1920

weatherData = []
screens = []
_restartTimer = None
_restartTimerConn = None
_restartInProgress = False
_updateRestartTimer = None
_updateRestartTimerConn = None
_lastExitTime = [0.0]
_overlayLastCheck = 0.0
_overlayScreen = None
_overlayMode = 0
_overlayInfoscreenOpen = False
_overlaySession = None
OVERLAY_CFG = CFG_DIR + "/TheWeather_overlay.cfg"
RADAR_ZOOM_CFG = CFG_DIR + "/TheWeather_radarzoom.cfg"
RADAR_ZOOM_LEVELS = list(range(5, 17))

def _debounced(minInterval=0.4):
    now = time.time()
    if now - _lastExitTime[0] < minInterval:
        return False
    _lastExitTime[0] = now
    return True

def _readOverlayConfig():
    try:
        with open(OVERLAY_CFG) as f:
            val = f.read().strip()
            return int(val) if val else 0
    except Exception:
        return 0

def _overlayCheckVisibility():
    global _overlayScreen, _overlayMode, _overlaySession, _overlayLastCheck
    if _overlayScreen is None:
        return
    now = time.time()
    if now - _overlayLastCheck < 0.15:
        return
    _overlayLastCheck = now
    try:
        cur_w = _detectCanvasWidth()
        if _overlayScreen.instance:
            try:
                _overlayScreen.instance.move(ePoint(cur_w - S(OVERLAY_CONTAINER_WIDTH) - S(OVERLAY_MARGIN_RIGHT), S(OVERLAY_Y)))
            except Exception as e:
                print("[TheWeather] reposition error:", e)
            try:
                _overlayScreen.instance.setZPosition(1000)
            except Exception as e:
                print("[TheWeather] setZPosition error:", e)
        liveTv = False
        try:
            liveTv = InfoBar.instance is not None
        except Exception:
            liveTv = False
        topScreen = screens[-1] if screens else None
        topIsInfoscreen = isinstance(topScreen, infoscreen)
        topIsRadarScreen = isinstance(topScreen, RadarScreen)
        anyPluginScreenOpen = len(screens) > 0

        systemMenuOpen = False
        try:
            if _overlaySession is not None:
                cd = _overlaySession.current_dialog
                if cd is not None and cd is not InfoBar.instance:
                    systemMenuOpen = True
        except Exception as e:
            print("[TheWeather] systemMenuOpen check error:", e)

        if _overlayMode > 0 and (topIsInfoscreen or topIsRadarScreen or (liveTv and not anyPluginScreenOpen and not systemMenuOpen)):
            _overlayScreen.show()
            try:
                if _overlayMode >= 2:
                    _overlayScreen["overlay_rain"].show()
                else:
                    _overlayScreen["overlay_rain"].hide()
            except Exception as e:
                print("[TheWeather] overlay_rain show/hide error:", e)
        else:
            _overlayScreen.hide()
    except Exception as e:
        print("[TheWeather] _overlayCheckVisibility: error:", e)


def _doIconpackRestart(session):
    main(session)

def _scheduleRestart(session):
    global _updateRestartTimer, _updateRestartTimerConn
    _updateRestartTimer = eTimer()
    _updateRestartTimerConn = safeTimerCallback(_updateRestartTimer, lambda: session.open(TryQuitMainloop, 3))
    _updateRestartTimer.start(50, True)

def _updateOverlayFromWeatherData():
    global _overlayScreen
    if _overlayScreen is None:
        return
    try:
        temp = weatherData["days"][0]["hours"][0]["temperature"]
        _overlayScreen["overlay_temp"].setText("%s" % int(round(temp)) + DEG + "C")
    except Exception as e:
        print("[TheWeather] _updateOverlayFromWeatherData: error:", e)

SavedLokaleWeer = []
lockaaleStad = ""
citynamedisplay = ""

sz_w = getDesktop(0).size().width()
sz_h = getDesktop(0).size().height()

SKIN_FACTOR = (sz_w / 1920.0) if sz_w > 2000 else 1.0
#SKIN_FACTOR = 0.75   # TEST 

def S(v):
    return int(round(v * SKIN_FACTOR))

# True only on scaled skins (WQHD/4K); FHD and HD are never affected by WQHD-only fixes
WQHD = SKIN_FACTOR != 1.0

def scaleSkin(skin):
    try:
        if config.plugins.TheWeather.dateformat.value == "dot":
            skin = skin.replace("Format:%a %d/%m/%y", "Format:%a %d.%m.%y")
    except Exception:
        pass
    if SKIN_FACTOR == 1.0:
        return skin
    import re
    def _nums(m):
        out = []
        for p in m.group(2).split(","):
            p = p.strip()
            try:
                out.append(str(S(int(p))))
            except ValueError:
                out.append(p)          # "center", "fill", ...
        return '%s="%s"' % (m.group(1), ",".join(out))
    skin = re.sub(r'\b(position|size|shadowOffset|itemHeight|borderWidth|scrollbarWidth|textOffset)="([^"]*)"', _nums, skin)
    skin = re.sub(r'font="([^";]+);(\d+)"', lambda m: 'font="%s;%d"' % (m.group(1), S(int(m.group(2)))), skin)
    def _addScale(m):
        tag = m.group(0)
        if ' scale=' in tag:
            return tag
        if tag.startswith("<ePixmap") or re.search(r'\spixmap=|alphatest=', tag):
            return tag[:-2].rstrip() + ' scale="1"/>'
        return tag
    skin = re.sub(r'<(?:ePixmap|widget)\b[^>]*/>', _addScale, skin)
    
    def _nativeListWidth(m):
        tag = m.group(0)
        mm = re.search(r'selectionPixmap="[^"]*list(\d+?)(\d\d)\.png"', tag)
        if not mm:
            return tag
        tag = re.sub(r'size="(\d+),(\d+)"', lambda z: 'size="%s,%s"' % (mm.group(1), z.group(2)), tag, 1)
        
        if 'name="zoomList"' in tag and 'backgroundColorSelected' not in tag:
            tag = tag[:-2].rstrip() + ' backgroundColorSelected="#0025009a"/>'
        return tag
    return re.sub(r'<widget\b[^>]*selectionPixmap="[^"]*"[^>]*/>', _nativeListWidth, skin)

def getLocWeer(iscity=None):
    global weatherData, _weatherFetchTime
    global lockaaleStad, citynamedisplay
    lockaaleStad = iscity
    mydata = stripCoords(iscity)
    try:
        citynumb = int(mydata.rsplit("-", 1)[1])
        
        cached = _weatherCacheGet(citynumb)
        if cached is not None:
            weatherData = cached
            _weatherFetchTime = _weatherCache[citynumb][0]
            citynamedisplay = str(mydata.rsplit("-", 1)[0])
            _updateOverlayFromWeatherData()
            return True
        
        # add Lululla edit
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/70.0.3538.77 Safari/537.36'}
        cookie_jar = cookielib.CookieJar()
        opener = urllib2.build_opener(urllib2.HTTPCookieProcessor(cookie_jar))
        urllib2.install_opener(opener)
        req = urllib2.Request("http://api.buienradar.nl/data/forecast/1.1/all/" + str(citynumb), data=None, headers=headers)
        handler = urllib2.urlopen(req, timeout=15)
        antw = handler.read()
        # add Lululla edit end
        weatherData = json.loads(antw)
        _weatherCachePut(citynumb, weatherData)
        _weatherFetchTime = time.time()
        citynamedisplay = str(mydata.rsplit("-", 1)[0])
        _updateOverlayFromWeatherData()
        return True
    except Exception as e:
        print("[TheWeather] getLocWeer: primaire lookup mislukt, fallback:", e)
        try:
            snewy = mydata.split("_")
            countycodenewy = ""
            citynamenewy = snewy[0]
            if len(snewy) >= 2:
                countycodenewy = snewy[1]
            # add Lululla edit
            headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/70.0.3538.77 Safari/537.36'}
            cookie_jar = cookielib.CookieJar()
            opener = urllib2.build_opener(urllib2.HTTPCookieProcessor(cookie_jar))
            urllib2.install_opener(opener)
            req = urllib2.Request("https://location.buienradar.nl/1.1/location/search?query=" + _urlQuote(citynamenewy), data=None, headers=headers)
            handler = urllib2.urlopen(req, timeout=15)
            antw = handler.read()
            # add Lululla edit end
            staddata = json.loads(antw)
            entryselect = 0
            entrselect = 0
            if citynamenewy:
                for ecpts in staddata:
                    countcode = str(ecpts["countrycode"]).lower()
                    if countcode == countycodenewy.lower():
                        entryselect = entrselect
                        break
                    entrselect += 1

            req = urllib2.Request("https://forecast.buienradar.nl/2.0/forecast/" + str(staddata[entryselect]["id"]), data=None, headers=headers)
            handler = urllib2.urlopen(req, timeout=15)
            antw = handler.read()
            weatherData = json.loads(antw)
            _weatherFetchTime = time.time()
            citynamedisplay = staddata[entryselect]["name"] + "  " + staddata[entryselect]["countrycode"]

            _updateOverlayFromWeatherData()
            return True
        except Exception as e:
            print(e)
            return False


def prefetchWeather(iscity):
    data, naam = getLocWeerFor(iscity)
    if not data:
        raise Exception("geen weerdata ontvangen")
    citynumb = int(stripCoords(iscity).rsplit("-", 1)[1])
    _weatherCachePut(citynumb, data)


def weatherCacheIsFresh(iscity):
    try:
        return _weatherCacheGet(int(stripCoords(iscity).rsplit("-", 1)[1])) is not None
    except Exception:
        return False


_reopenTimer = None
_reopenTimerConn = None

def reopenSevendays(session):
    global _reopenTimer, _reopenTimerConn
    def _open():
        try:
            session.open(sevendays)
        except Exception as e:
            print("[TheWeather] reopenSevendays: openen mislukt:", e)
    _reopenTimer = eTimer()
    _reopenTimerConn = safeTimerCallback(_reopenTimer, _open)
    _reopenTimer.start(300, True)


def getLocWeerFor(inputCity):
    inputCity = stripCoords(inputCity)
    try:
        citynumb = int(inputCity.rsplit("-", 1)[1])
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/70.0.3538.77 Safari/537.36'}
        cookie_jar = cookielib.CookieJar()
        opener = urllib2.build_opener(urllib2.HTTPCookieProcessor(cookie_jar))
        urllib2.install_opener(opener)
        req = urllib2.Request("http://api.buienradar.nl/data/forecast/1.1/all/" + str(citynumb), data=None, headers=headers)
        handler = urllib2.urlopen(req, timeout=15)
        antw = handler.read()
        data = json.loads(antw)
        naam = str(inputCity.rsplit("-", 1)[0])
        return data, naam
    except Exception as e:
        print("[TheWeather] getLocWeerFor: primaire lookup mislukt, fallback:", e)
        try:
            snewy = inputCity.replace(" ", "%20").split("_")
            countycodenewy = ""
            citynamenewy = snewy[0]
            if len(snewy) >= 2:
                countycodenewy = snewy[1]
            headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/70.0.3538.77 Safari/537.36'}
            cookie_jar = cookielib.CookieJar()
            opener = urllib2.build_opener(urllib2.HTTPCookieProcessor(cookie_jar))
            urllib2.install_opener(opener)
            req = urllib2.Request("https://location.buienradar.nl/1.1/location/search?query=" + _urlQuote(citynamenewy), data=None, headers=headers)
            handler = urllib2.urlopen(req, timeout=15)
            antw = handler.read()
            staddata = json.loads(antw)
            entryselect = 0
            entrselect = 0
            if citynamenewy:
                for ecpts in staddata:
                    countcode = str(ecpts["countrycode"]).lower()
                    if countcode == countycodenewy.lower():
                        entryselect = entrselect
                        break
                    entrselect += 1
            req = urllib2.Request("https://forecast.buienradar.nl/2.0/forecast/" + str(staddata[entryselect]["id"]), data=None, headers=headers)
            handler = urllib2.urlopen(req, timeout=15)
            antw = handler.read()
            data = json.loads(antw)
            naam = staddata[entryselect]["name"] + "  " + staddata[entryselect]["countrycode"]
            return data, naam
        except Exception as e:
            print("getLocWeerFor error:", e)
            return None, None

_rainCache = {}
_RAIN_CACHE_TTL = 4 * 60

def _rainCacheGet(key):
    item = _rainCache.get(key)
    if item and time.time() - item[0] < _RAIN_CACHE_TTL:
        return item[1]
    return None

def _rainCachePut(key, data):
    _rainCache[key] = (time.time(), data)

def _rainValueToMmh(value):
    try:
        v = int(value)
    except (TypeError, ValueError):
        return 0.0
    if v <= 0:
        return 0.0
    return round(10 ** ((v - 109) / 32.0), 2)



def _getOpenMeteoRain(lat, lon):
    url = "https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s&minutely_15=precipitation&forecast_days=1" % (lat, lon)
    try:
        req = urllib2.Request(url, data=None, headers={'User-Agent': 'Mozilla/5.0'})
        handler = urllib2.urlopen(req, timeout=10)
        antw = handler.read()
        if PY3 and isinstance(antw, bytes):
            antw = antw.decode("utf-8", "ignore")
        data = json.loads(antw)
        tijden = data["minutely_15"]["time"]
        neerslag = data["minutely_15"]["precipitation"]
        now_str = time.strftime("%Y-%m-%dT%H:%M", time.gmtime())
        result = []
        started = False
        for tijd, mm in zip(tijden, neerslag):
            if not started:
                if tijd < now_str:
                    continue
                started = True
            result.append((tijd.split("T")[1], round(float(mm) * 4, 2)))
        return result[:24] if result else None
    except Exception as e:
        print("[TheWeather] _getOpenMeteoRain error:", e)
        return None

def getRainNowcast(lat, lon):
    if lat is None or lon is None:
        return None
    cachekey = "%.3f,%.3f" % (lat, lon)
    cached = _rainCacheGet(cachekey)
    if cached is not None:
        return cached

    inNlBe = 49.4 <= lat <= 53.7 and 2.3 <= lon <= 7.3
    urls = []
    if inNlBe:
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/70.0.3538.77 Safari/537.36'}
        urls = [
            "https://gadgets.buienradar.nl/data/raintext?lat=%s&lon=%s" % (lat, lon),
            "https://gpsgadget.buienradar.nl/data/raintext?lat=%s&lon=%s" % (lat, lon),
        ]
    for url in urls:
        try:
            req = urllib2.Request(url, data=None, headers=headers)
            handler = urllib2.urlopen(req, timeout=10)
            antw = handler.read()
            if PY3 and isinstance(antw, bytes):
                antw = antw.decode("utf-8", "ignore")
            result = []
            for line in antw.strip().splitlines():
                if "|" not in line:
                    continue
                val, tijd = line.split("|", 1)
                result.append((tijd.strip(), _rainValueToMmh(val.strip())))
            if result:
                _rainCachePut(cachekey, result)
                return result
        except Exception as e:
            print("[TheWeather] getRainNowcast error (%s):" % url, e)

    result = _getOpenMeteoRain(lat, lon)
    if result:
        _rainCachePut(cachekey, result)
    return result

def rainNowcastText(rainData):
    if not rainData:
        return ""
    RAIN_THRESHOLD = 0.15
    now_mmh = rainData[0][1]
    if now_mmh >= RAIN_THRESHOLD:
        for idx, (tijd, mmh) in enumerate(rainData):
            if mmh < RAIN_THRESHOLD:
                return _("Rain stops in ~%d min") % (idx * 5)
        return _("Rain (2h+)")
    for idx, (tijd, mmh) in enumerate(rainData):
        if mmh >= RAIN_THRESHOLD:
            return _("Rain in ~%d min") % (idx * 5)
    return ""

def safeLoadPNG(path):
    if sys.version_info[0] < 3 and isinstance(path, unicode):
        path = path.encode("utf-8")
    try:
        return loadPNG(path)
    except Exception as e:
        print("[TheWeather] safeLoadPNG error:", e)
        return None

def icontotext(icon):
    text = ""
    if icon == "a":
        text = _("Sunny / Clear")
    elif icon == "aa":
        text = _("Clear night")
    elif icon == "b":
        text = _("Sunny few clouds")
    elif icon == "bb":
        text = _("Light cloudy")
    elif icon == "c":
        text = _("Heavy clouds")
    elif icon == "cc":
        text = _("Heavy clouds")
    elif icon == "d":
        text = _("Changeable and chance of mist")
    elif icon == "dd":
        text = _("Changeable and chance of mist")
    elif icon == "f":
        text = _("Sunny and chance of showers")
    elif icon == "ff":
        text = _("Cloudy and chance of showers")
    elif icon == "g":
        text = _("Sunny and chance of thundershowers")
    elif icon == "gg":
        text = _("Showers and chance of thunder")
    elif icon == "j":
        text = _("Mostly sunny")
    elif icon == "jj":
        text = _("Mostly clear")
    elif icon == "m":
        text = _("Heavy clouds showers possible")
    elif icon == "mm":
        text = _("Heavy clouds showers possible")
    elif icon == "n":
        text = _("Sunny and chance of mist")
    elif icon == "nn":
        text = _("Clear and chance of mist")
    elif icon == "q":
        text = _("Heavy clouds  heavy showers")
    elif icon == "qq":
        text = _("Heavy clouds  heavy showers")
    elif icon == "r":
        text = _("Cloudy")
    elif icon == "rr":
        text = _("Cloudy")
    elif icon == "s":
        text = _("Heavy clouds  thundershowers")
    elif icon == "ss":
        text = _("Heavy clouds  thundershowers")
    elif icon == "t":
        text = _("Heavy clouds and heavy snowfall")
    elif icon == "tt":
        text = _("Heavy clouds and heavy snowfall")
    elif icon == "u":
        text = _("Changeable cloudy light snowfall")
    elif icon == "uu":
        text = _("Changeable cloudy light snowfall")
    elif icon == "v":
        text = _("Heavy clouds light snowfall")
    elif icon == "vv":
        text = _("Heavy clouds light snowfall")
    elif icon == "w":
        text = _("Heavy clouds winter rainfall")
    elif icon == "ww":
        text = _("Heavy clouds winter rainfall")
    else:
        text = _("No info")
    return text


def iconToBgCategory(icon):
    icon = (icon or "").strip().lower()
    base = icon[0] if icon else ""
    mapping = {
        "a": "sunny", "j": "sunny",
        "b": "cloudy", "c": "cloudy", "r": "cloudy",
        "d": "mist", "n": "mist",
        "f": "rain", "m": "rain", "q": "rain", "w": "rain",
        "g": "thunder", "s": "thunder",
        "t": "snow", "u": "snow", "v": "snow",
    }
    return mapping.get(base, "")


AUTO_BG_DIR = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/backgrounds/auto/"
AUTO_BG_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp")
AUTO_BG_ZIP_URL = "https://github.com/Caught/TheWeather/releases/latest/download/backgrounds_auto.zip"
PLUGIN_DIR = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/"
VERSION_URL = "https://raw.githubusercontent.com/Caught/TheWeather/main/version.txt"
PLUGIN_ZIP_URL = "https://github.com/Caught/TheWeather/releases/latest/download/PLUGIN_ZIP_URL.zip"
UPDATE_EXCLUDE_PREFIXES = ("backgrounds/",)
UPDATE_CHECK_INTERVAL = 20  # min
UPDATE_CHECK_CFG = CFG_DIR + "/lastupdatecheck.cfg"

def _versionTuple(v):
    try:
        return tuple(int(x) for x in v.strip().split("."))
    except Exception:
        return (0,)

def _shouldCheckForUpdate():
    try:
        with open(UPDATE_CHECK_CFG, "r") as f:
            last = float(f.read().strip())
        return (time.time() - last) >= UPDATE_CHECK_INTERVAL
    except Exception:
        return True

def _markUpdateChecked():
    try:
        with open(UPDATE_CHECK_CFG, "w") as f:
            f.write(str(time.time()))
    except Exception as e:
        print("[TheWeather] _markUpdateChecked error:", e)

def findAutoBgFile(category):
    if not category:
        return None
    for ext in AUTO_BG_EXTENSIONS:
        pad = os.path.join(AUTO_BG_DIR, category + ext)
        if os.path.exists(pad):
            return pad
    return None

HOLIDAY_BACKGROUNDS = [
    (10, 25, 10, 31, "halloween"),
    (12, 20, 12, 26, "christmas"),
    (12, 28, 1, 2, "newyear"),
    (3, 26, 3, 29, "easter"),      
]

def getHolidayBgCategory():
    global holidayBackgroundsEnabled
    if not holidayBackgroundsEnabled:
        return None
    now = time.localtime()
    month, day = now.tm_mon, now.tm_mday
    for sm, sd, em, ed, cat in HOLIDAY_BACKGROUNDS:
        if sm == em:
            if month == sm and sd <= day <= ed:   # <-- month == sm toegevoegd
                return cat
        elif (month == sm and day >= sd) or (month == em and day <= ed) or (sm < month < em):
            return cat
    return None

def isNightTime():
    global weatherData
    try:
        dag = weatherData["days"][0]
        sunrise = dag.get("sunrise", "")
        sunset = dag.get("sunset", "")
        if not sunrise or not sunset:
            return False
        now = time.localtime()
        nowMin = now.tm_hour * 60 + now.tm_min
        sr = sunrise.split("T")[1]
        ss = sunset.split("T")[1]
        srMin = int(sr[:2]) * 60 + int(sr[3:5])
        ssMin = int(ss[:2]) * 60 + int(ss[3:5])
        return not (srMin <= nowMin < ssMin)
    except Exception:
        return False

def getAutoWeatherBackground():
    global weatherData
    defaultBg = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/backgroundhd.png"

    holidayCat = getHolidayBgCategory()
    if holidayCat:
        holidayBg = findAutoBgFile(holidayCat)
        if holidayBg:
            return holidayBg

    try:
        icon = weatherData["days"][0]["hours"][0]["iconcode"]
    except Exception:
        return defaultBg
    category = iconToBgCategory(icon)
    if not category:
        return defaultBg

    if isNightTime():
        nightCategory = "clear" if category == "sunny" else category
        nightBg = findAutoBgFile(nightCategory + "_night")
        if nightBg:
            return nightBg
    bgfile = findAutoBgFile(category)
    return bgfile if bgfile else defaultBg

def winddirtext(dirtext):
    text = ""
    if dirtext == "N":
        text = _("N")
    elif dirtext == "NO":
        text = _("NE")
    elif dirtext == "O":
        text = _("E")
    elif dirtext == "ZO":
        text = _("SE")
    elif dirtext == "Z":
        text = _("S")
    elif dirtext == "ZW":
        text = _("SW")
    elif dirtext == "W":
        text = _("W")
    elif dirtext == "NW":
        text = _("NW")
    return text


def kmh_to_beaufort(kmh):
    
    try:
        kmh = float(kmh)
    except (TypeError, ValueError):
        return None
    thresholds = [1, 6, 12, 20, 29, 39, 50, 62, 75, 89, 103, 118]
    for bft, upper in enumerate(thresholds):
        if kmh < upper:
            return bft
    return 12


def windspeed_with_beaufort(kmh):
    try:
        unit = config.plugins.TheWeather.windunit.value
        showBft = config.plugins.TheWeather.beaufort.value
    except Exception:
        unit, showBft = "kmh", True
    bft = kmh_to_beaufort(kmh)
    if bft is None:
        return str(kmh) + " km/h"
    if unit == "ms":
        speed = "%.1f m/s" % (float(kmh) / 3.6)
    else:
        speed = "%s km/h" % kmh
    if showBft:
        return "%s (Bft %s)" % (speed, bft)
    return speed


def localWeatherAlert(dayData):
    
    if not dayData:
        return "", ""

    try:
        windkmh = float(dayData.get("windspeed", 0) or 0)
    except (TypeError, ValueError):
        windkmh = 0
    try:
        rainmm = float(dayData.get("precipitationmm", 0) or 0)
    except (TypeError, ValueError):
        rainmm = 0
    try:
        feeltemp = float(dayData.get("feeltemperature", dayData.get("maxtemperature", 0)) or 0)
    except (TypeError, ValueError):
        feeltemp = 0

    bft = kmh_to_beaufort(windkmh)
    kandidaten = []  

    # Wind: from Bft 7 (near gale)
    if bft is not None and bft >= 9:
        kandidaten.append((3, "red", _("Heavy storm!")))
    elif bft is not None and bft >= 7:
        kandidaten.append((2, "orange", _("Strong wind!")))

    # Precipitation
    if rainmm >= 30:
        kandidaten.append((3, "red", _("Very heavy rain!")))
    elif rainmm >= 15:
        kandidaten.append((2, "orange", _("Heavy rain!")))

    # Heat (yellow/orange/red)
    if feeltemp >= 35:
        kandidaten.append((3, "red", _("Extreme heat!")))
    elif feeltemp >= 30:
        kandidaten.append((2, "orange", _("Warm weather!")))

    # Cold (blue, separate scale independent of the red/orange/yellow chain)
    if feeltemp <= -15:
        kandidaten.append((3, "blue", _("Extreme cold!")))
    elif feeltemp <= -8:
        kandidaten.append((2, "blue", _("Severe cold!")))

    if not kandidaten:
        return "", ""

    # Highest priority wins; in case of equal priority: red > orange > blue > yellow
    kleur_volgorde = {"red": 3, "orange": 2, "blue": 1, "yellow": 0}
    kandidaten.sort(key=lambda k: (k[0], kleur_volgorde.get(k[1], 0)), reverse=True)
    _prio, kleur, tekst = kandidaten[0]
    return kleur, tekst

# ---------------------------------------------------------------------------
# Official weather warnings: MeteoAlarm (EUMETNET), legacy Atom feed per country
# Content: EUMETNET/MeteoAlarm, licensed under terms equivalent to CC BY 4.0
# ---------------------------------------------------------------------------
MA_FEED_URL = "https://feeds.meteoalarm.org/feeds/meteoalarm-legacy-atom-"
MA_CACHE_TTL = 15 * 60
_MA_NS = {"a": "http://www.w3.org/2005/Atom", "cap": "urn:oasis:names:tc:emergency:cap:1.2"}
_MA_LEVEL = {"yellow": 1, "orange": 2, "red": 3}
_MA_SEV = {"moderate": "yellow", "severe": "orange", "extreme": "red"}
_maCache = {}          # country -> (fetch time, list of warnings)
_maBusy = {}           # country -> True while a download thread runs
_maStamp = [0]         # changes after every successful download


def _maIsoToTs(s):
    # "2026-12-22T08:00:00+00:00" -> UTC timestamp
    try:
        import calendar
        s = (s or "").strip()
        ts = calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))
        m = re.search(r"([+-])(\d\d):?(\d\d)$", s[19:])
        if m:
            off = int(m.group(2)) * 3600 + int(m.group(3)) * 60
            ts = ts - off if m.group(1) == "+" else ts + off
        return ts
    except Exception:
        return None


def _maUnescape(t):
    t = t or ""
    for _i in range(2):
        t = t.replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'")
    return t.strip()


def parseMeteoalarm(xmldata, now=None):
    # returns (warnings still valid at 'now', {EMMA_ID: region name})
    import xml.etree.ElementTree as ET
    if now is None:
        now = time.time()
    root = ET.fromstring(xmldata)
    warnings, regions = [], {}
    titleRe = re.compile(r"^\s*(Yellow|Orange|Red)\s+(.*?)\s*Warning\b", re.I)
    for e in root.findall("a:entry", _MA_NS):
        try:
            gid = (e.findtext("cap:geocode/a:value", "", _MA_NS) or e.findtext("cap:geocode/value", "", _MA_NS)).strip()
            area = _maUnescape(e.findtext("cap:areaDesc", "", _MA_NS))
            if gid:
                regions[gid] = area
            if e.findtext("cap:status", "Actual", _MA_NS).strip().lower() != "actual":
                continue
            if e.findtext("cap:message_type", "", _MA_NS).strip().lower() == "cancel":
                continue
            exp = _maIsoToTs(e.findtext("cap:expires", "", _MA_NS))
            if exp is None or exp <= now:
                continue
            onset = _maIsoToTs(e.findtext("cap:onset", "", _MA_NS) or e.findtext("cap:effective", "", _MA_NS)) or now
            m = titleRe.match(_maUnescape(e.findtext("a:title", "", _MA_NS)))
            if m:
                colour, kind = m.group(1).lower(), m.group(2).strip()
            else:
                colour, kind = _MA_SEV.get(e.findtext("cap:severity", "", _MA_NS).strip().lower(), ""), ""
            if colour not in _MA_LEVEL:
                continue
            warnings.append({"id": gid, "area": area, "colour": colour, "level": _MA_LEVEL[colour],
                             "kind": kind, "onset": onset, "expires": exp})
        except Exception as ex:
            print("[TheWeather] Meteoalarm entry error:", ex)
    return warnings, regions

# Regions known in advance (matched by name, because a feed only lists regions with warnings)
MA_PRESET_REGIONS = {
    "belgium": [
        ("West-Vlaanderen", "west-vlaanderen|flandre occidentale|west flanders"),
        ("Oost-Vlaanderen", "oost-vlaanderen|flandre orientale|east flanders"),
        ("Antwerpen", "antwerpen|anvers|antwerp"),
        ("Limburg", "limburg|limbourg"),
        ("Vlaams-Brabant", "vlaams-brabant|brabant flamand|flemish brabant"),
        ("Brussel", "brussel|bruxelles|brussels|brussel-hoofdstad|bruxelles-capitale"),
        ("Waals-Brabant", "waals-brabant|brabant wallon|walloon brabant"),
        ("Henegouwen", "henegouwen|hainaut"),
        ("Namen", "namen|namur"),
        ("Luik", "luik|liege"),
        ("Luxemburg", "luxemburg|luxembourg"),
        ("Kust", "kust|cote|coast"),
    ],
}


def _maNorm(text):
    
    try:
        import unicodedata
        if not PY3 and not isinstance(text, unicode):
            text = text.decode("utf-8", "ignore")
        text = unicodedata.normalize("NFKD", text)
        text = "".join(c for c in text if not unicodedata.combining(c))
    except Exception:
        pass
    return re.sub(r"[^a-z]", "", text.lower())


def _maMatchRegion(w, regionId):
    if not regionId:
        return True
    if regionId.startswith("name:"):
        names = [_maNorm(n) for n in regionId[5:].split("|")]
        return _maNorm(w["area"]) in names
    return w["id"] == regionId

def pickMeteoalarm(warnings, regionId, now=None, horizon=24 * 3600):
    # most important warning for one region ("" = whole country):
    # active now first, otherwise the one starting first within 'horizon'
    if now is None:
        now = time.time()
    best = {}
    for w in warnings:
        if not _maMatchRegion(w, regionId):
            continue
        if w["onset"] > now + horizon:
            continue
        key = (w["id"], w["kind"], w["onset"] <= now)
        cur = best.get(key)
        if cur is None or (w["level"], -w["onset"]) > (cur["level"], -cur["onset"]):
            best[key] = w
    if not best:
        return None
    lst = sorted(best.values(), key=lambda w: (w["onset"] <= now, w["level"], -w["onset"]), reverse=True)
    top = dict(lst[0])
    top["others"] = []
    seen = [(top["kind"], top["onset"] <= now)]
    for w in lst[1:]:
        k = (w["kind"], w["onset"] <= now)
        if k not in seen:
            seen.append(k)
            top["others"].append(w)
    top["count"] = 1 + len(top["others"])
    return top


def _maRegionFile(country):
    return CFG_DIR + "/TheWeather_maregions_" + country + ".cfg"


def meteoalarmRegions(country):
    # regions seen so far for this country (a feed only lists regions that have warnings)
    regions = {}
    try:
        for line in readLines(_maRegionFile(country)):
            if "|" in line:
                gid, name = line.split("|", 1)
                regions[gid.strip()] = name.strip()
    except Exception:
        pass
    return regions


def _maSaveRegions(country, newRegions):
    try:
        regions = meteoalarmRegions(country)
        if all(regions.get(k) == v for k, v in newRegions.items()):
            return
        regions.update(newRegions)
        if not os.path.isdir(CFG_DIR):
            os.makedirs(CFG_DIR)
        with io.open(_maRegionFile(country), "w", encoding="utf-8") as f:
            for gid in sorted(regions):
                name = regions[gid]
                if not PY3 and not isinstance(name, unicode):
                    name = name.decode("utf-8", "ignore")
                f.write(u"%s|%s\n" % (gid, name))
    except Exception as e:
        print("[TheWeather] Meteoalarm region save error:", e)


def _maWorker(country):
    try:
        req = urllib2.Request(MA_FEED_URL + country, data=None, headers={"User-Agent": "TheWeather Enigma2 plugin"})
        handler = urllib2.urlopen(req, timeout=15)
        data = handler.read()
        handler.close()
        warnings, regions = parseMeteoalarm(data)
        _maCache[country] = (time.time(), warnings)
        _maSaveRegions(country, regions)
        _maStamp[0] += 1
        print("[TheWeather] Meteoalarm %s: %d valid warnings" % (country, len(warnings)))
    except Exception as e:
        print("[TheWeather] Meteoalarm download error:", e)
        # keep old data, but try again in 5 minutes instead of on every call
        old = _maCache.get(country, (0, []))[1]
        _maCache[country] = (time.time() - MA_CACHE_TTL + 300, old)
    _maBusy[country] = False


def meteoalarmRefresh(country=None, force=False):
    # starts a download in the background when the data is older than MA_CACHE_TTL
    if country is None:
        country = config.plugins.TheWeather.maCountry.value
    if not country or country == "off" or _maBusy.get(country):
        return
    if not force and time.time() - _maCache.get(country, (0, []))[0] < MA_CACHE_TTL:
        return
    _maBusy[country] = True
    t = threading.Thread(target=_maWorker, args=(country,))
    t.daemon = True
    t.start()


_MA_KINDS = {
    "wind": "Wind", "rain": "Rain", "thunderstorm": "Thunderstorm", "thunderstorms": "Thunderstorm",
    "snowice": "Snow/ice", "snow": "Snow/ice", "ice": "Snow/ice", "fog": "Fog",
    "extremehightemperature": "Heat", "hightemperature": "Heat",
    "extremelowtemperature": "Cold", "lowtemperature": "Cold",
    "coastalevent": "Coastal event", "forestfire": "Forest fire", "avalanche": "Avalanches",
    "avalanches": "Avalanches", "rainflood": "Flooding", "flood": "Flooding", "flooding": "Flooding",
}

def _maKindText(kind):
    key = re.sub(r"[^a-z]", "", (kind or "").lower())
    if key in _MA_KINDS:
        return _(_MA_KINDS[key])
    return toStr(kind) or _("Warning")

def _maLine(w, now):
    kind = _maKindText(w["kind"])
    if w["onset"] <= now:
        lt = time.localtime(w["expires"])
        word = _("until")
    else:
        lt = time.localtime(w["onset"])
        word = _("from")
    hhmm = time.strftime("%H:%M", lt)
    if lt.tm_yday != time.localtime(now).tm_yday:
        hhmm = _(time.strftime("%a", lt)) + " " + hhmm
    return "%s %s %s" % (kind, word, hhmm)


def meteoalarmAlert():
    # (colour, text) for the main screen, or ("", "") when there is no official warning
    country = config.plugins.TheWeather.maCountry.value
    if country == "off":
        return "", ""
    meteoalarmRefresh(country)
    region = config.plugins.TheWeather.maRegion.value
    if region == "all":
        region = ""
    w = pickMeteoalarm(_maCache.get(country, (0, []))[1], region)
    if not w:
        return "", ""
    now = time.time()
    text = _maLine(w, now)
    for o in w["others"][:2]:
        text += "\n" + _maLine(o, now)
    if len(w["others"]) > 2:
        text += " (+%d)" % (len(w["others"]) - 2)
    return w["colour"], text

def checkInternet():
    try:
        response = urlopen("http://google.com", None, 5)
        response.close()
    except HTTPError:
        return False
    except URLError:
        return False
    else:
        return True


class sevendays(Screen):
    def __init__(self, session):
        Screen.__init__(self, session)
        AddNewScreen(self)
        self.onClose.append(self._cleanupPicload)
        self.onClose.append(lambda: RemoveScreen(self))
        dayinfoblok = ""
        global weatherData
        dataDagen = weatherData["days"]
        self.selected = 0
        self.hourStep = 1
        protemp = []
        peocpic = ""
        try:
            for procdays in dataDagen:
                for prochours in procdays["hours"]:
                    protemp.append(round(prochours["temperature"]))
                if len(protemp) > 3:
                    break
        except Exception as e:
            print("[TheWeather] protemp berekening mislukt:", e)
        if len(protemp) < 2:
            peocpic = "tempeven.png"
        elif protemp[0] > protemp[1]:
            peocpic = "tempcold.png"
        elif protemp[0] < protemp[1]:
            peocpic = "temphot.png"
        else:
            peocpic = "tempeven.png"
        peocpichd = """<widget name="temptrend" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/%s" position="1112,143" size="90,80" zPosition="2" alphatest="blend"/>""" % (peocpic)
        peocpicsd = """<widget name="temptrend" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/%s" position="752,99" size="60,53" scale="1" zPosition="2" alphatest="on"/>""" % (peocpic)
        if sz_w > 1800:
            for day in range(0, 7):
                uurcount = 0
                dagen = dataDagen[day + 1]
                happydays = dataDagen[day]
                windkracht = "na"
                losticon = "na"
                dataUrr = "na"
                sunrise = "na"
                sunset = "na"
                try:
                    windkracht = dataDagen[0]["hours"][0]["winddirection"]
                    dataUrr = dataDagen[0]["hours"][0]["iconcode"]
                    sunrise = (str(dataDagen[0]["sunrise"]).split("T")[1])[:-3]
                    sunset = (str(dataDagen[0]["sunset"]).split("T")[1])[:-3]
                except Exception as e:
                    print("[TheWeather] sevendays: dagdata ontbreekt (HD):", e)
                    0+0
                if happydays.get("iconcode"):
                    losticon = happydays["iconcode"]
                dagenbefore = dataDagen[day]
                curtemp = int(dagenbefore["maxtemperature"])
                tempdiff = (int(dataDagen[day + 1]["maxtemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff*31
                yposline = (1200-(curtemp*31))-lineheight
                curtemp = int(dagenbefore["mintemperature"])
                tempdiff = (int(dataDagen[day + 1]["mintemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff*31
                yposline = (1200-(curtemp*31))-lineheight
                dayinfoblok += """
                    <widget name="bigWeerIcon1""" + str(day) + """" position="636,102" size="150,150" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/iconbighd/""" + str(dataUrr) + """.png" zPosition="3" alphatest="blend"/>
                    <widget name="bigDirIcon1""" + str(day) + """" position="1170,343" size="42,42" scale="1" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/""" + str(windkracht) + """.png" zPosition="1" alphatest="blend"/>
                    <widget name="dayIconSmall""" + str(day) + """" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/iconhd/""" + str(losticon) + """.png" position=\"""" + str(131 + (248 * day)) + """,498" size="72,72" zPosition="3" alphatest="blend"/>
                    <widget render="Label" source="smallday2""" + str(day) + """" position=\"""" + str(138 + (248 * day)) + """,461" size="135,40" zPosition="3" valign="center" halign="left" font="Regular;34" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="maxtemp2""" + str(day) + """" position=\"""" + str(130 + (248 * day)) + """,571" size="90,54" zPosition="3" font="Regular;48" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2" />
                    <widget render="Label" source="minitemp2""" + str(day) + """" position=\"""" + str(240 + (248 * day)) + """,587" size="90,36" zPosition="3" valign="center" halign="left" font="Regular;28" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="weertype2""" + str(day) + """" position=\"""" + str(104 + (248 * day)) + """,617" size="220,86" zPosition="3" valign="center" halign="center" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="sunriselab" position="625,362" size="200,40" zPosition="3" font="Regular;28" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/iconhd/sunupdownhd.png" zPosition="3" position="650,295" size="120,60" alphatest="blend"/>"""
                dataUrr = dataDagen[day].get("hours") or []
                self["bigWeerIcon1" + str(day)] = Pixmap()
                self["bigDirIcon1" + str(day)] = Pixmap()
                self["smallday2" + str(day)] = StaticText()
                self["maxtemp2" + str(day)] = StaticText()
                self["minitemp2" + str(day)] = StaticText()
                self["weertype2" + str(day)] = StaticText()
                self["sunriselab" + str(day)] = StaticText()
                for slotIdx in range(0, 8):
                    code = dataUrr[slotIdx]["iconcode"] if slotIdx < len(dataUrr) else "na"
                    dayinfoblok += """<widget name="dayIcon""" + str(day) + str(slotIdx) + """" position=\"""" + str(120 + (216 * slotIdx)) + """,749" size="72,72" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/iconhd/""" + code + """.png" zPosition="1" alphatest="blend"/>"""

            for uur in range(0, 8):
                slotNr = uur
                dayinfoblok += """<widget name="vlakuur""" + str(slotNr) + """" position=\"""" + str(98 + (216 * slotNr)) + """,736" size="191,305" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/patches/vlak_uur.png" zPosition="0" alphatest="blend"/>"""
                dayinfoblok += """
                    <widget render="Label" source="dayhour3""" + str(uur) + """" position=\"""" + str(193 + (216 * uur)) + """,757" size="90,42" zPosition="3" valign="center" halign="right" font="Regular;33" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="daytemp3""" + str(uur) + """" position=\"""" + str(120 + (216 * uur)) + """,820" size="180,54" zPosition="3" valign="center" halign="left" font="Regular;48" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="sunpercent3""" + str(uur) + """" position=\"""" + str(168 + (216 * uur)) + """,883" size="123,32" zPosition="3" valign="center" halign="left" font="Regular;27" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="daypercent3""" + str(uur) + """" position=\"""" + str(168 + (216 * uur)) + """,922" size="120,30" zPosition="3" valign="center" halign="left" font="Regular;27" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="hrdayper3""" + str(uur) + """" position=\"""" + str(168 + (216 * uur)) + """,961" size="123,32" zPosition="3" valign="center" halign="left" font="Regular;27" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="dayspeed3""" + str(uur) + """" position=\"""" + str(168 + (216 * uur)) + """,1000" size="123,32" zPosition="3" valign="center" halign="left" font="Regular;27" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="sunicon""" + str(uur) + """" position=\"""" + str(114 + (216 * uur)) + """,879" size="36,36" zPosition="3" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/sunpchd.png" alphatest="blend"/>
                    <widget name="rainicon""" + str(uur) + """" position=\"""" + str(116 + (216 * uur)) + """,921" size="30,30" zPosition="3" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/rainhd.png" alphatest="blend"/>
                    <widget name="rhicon""" + str(uur) + """" position=\"""" + str(120 + (216 * uur)) + """,960" size="23,30" zPosition="3" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/rhhd.png" alphatest="blend"/>
                    <widget name="windicon""" + str(uur) + """" position=\"""" + str(119 + (216 * uur)) + """,997" size="38,38" zPosition="3" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/turbinehd.png" alphatest="blend"/>"""
                self["vlakuur" + str(uur)] = Pixmap()
                self["sunicon" + str(uur)] = Pixmap()
                self["rainicon" + str(uur)] = Pixmap()
                self["rhicon" + str(uur)] = Pixmap()
                self["windicon" + str(uur)] = Pixmap()
                self["dayhour3" + str(uur)] = StaticText()
                self["daytemp3" + str(uur)] = StaticText()
                self["sunpercent3" + str(uur)] = StaticText()
                self["daypercent3" + str(uur)] = StaticText()
                self["hrdayper3" + str(uur)] = StaticText()
                self["dayspeed3" + str(uur)] = StaticText()
            skin = """
                    <screen name="sevenday" title="seven" flags="wfNoBorder" position="center,center" size="1920,1080" backgroundColor="#ff000000">
                    <widget name="bgpic" position="0,0" size="1920,1080" zPosition="-1" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/backgroundhd.png" position="center,center" size="1920,1080" zPosition="0" alphatest="blend"/>
                    <widget source="global.CurrentTime" render="Label" position="1634,35" size="225,45" transparent="1" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                    <widget source="global.CurrentTime" render="Label" position="1409,72" size="450,35" transparent="1" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                    <widget name="updateTime" position="1619,1040" size="240,36" zPosition="3" font="Regular;28" halign="right" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="yellowdot" position="275,463" size="36,36" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yeldothd.png" zPosition="3" alphatest="blend"/>
                    <widget render="Label" source="city1" position="608,44" size="705,64" zPosition="3" valign="center" halign="center" font="Regular;48" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="bigtemp1" position="870,122" size="353,118" zPosition="3" valign="center" halign="left" font="Regular;108" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="bigweathertype1" position="870,298" size="480,40" zPosition="3" valign="center" halign="left" font="Regular;28" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="GevoelsTemp1" position="870,250" size="354,40" zPosition="3" valign="center" halign="left" font="Regular;28" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="winddir1" position="870,346" size="345,40" zPosition="3" valign="center" halign="left" font="Regular;28" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="weatheralertbg1" position="1322,240" size="588,144" zPosition="2" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/alert/vlak_alert.png" alphatest="blend"/>
                    <widget name="weatheralerticon1" position="1332,244" size="64,64" zPosition="4" alphatest="blend" transparent="1"/>
                    <widget name="weatheralert1" position="1430,244" size="470,64" zPosition="3" valign="center" halign="left" font="Regular;48" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>""" + peocpichd + dayinfoblok + """
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/menubuttons.png" position="1423,46" size="254,54" zPosition="3" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red34.png" position="98,1046" size="26,26" alphatest="blend"/>
                    <widget name="key_red" position="132,1040" size="320,36" zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" shadowColor="black" shadowOffset="-2,-2" transparent="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/green34.png" position="530,1046" size="26,26" alphatest="blend"/>
                    <widget name="key_green" position="564,1040" size="320,36" zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" shadowColor="black" shadowOffset="-2,-2" transparent="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow34.png" position="962,1046" size="26,26" alphatest="blend"/>
                    <widget name="key_yellow" position="996,1040" size="320,36" zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" shadowColor="black" shadowOffset="-2,-2" transparent="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/blue34.png" position="1394,1046" size="26,26" alphatest="blend"/>
                    <widget name="key_blue" position="1428,1040" size="320,36" zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" shadowColor="black" shadowOffset="-2,-2" transparent="1"/>
                    </screen>"""
        else:
            for day in range(0, 7):
                uurcount = 0
                dagen = dataDagen[day + 1]
                happydays = dataDagen[day]
                windkracht = "na"
                losticon = "na"
                dataUrr = "na"
                sunrise = "na"
                sunset = "na"
                try:
                    windkracht = dataDagen[0]["hours"][0]["winddirection"]
                    dataUrr = dataDagen[0]["hours"][0]["iconcode"]
                    sunrise = (str(dataDagen[0]["sunrise"]).split("T")[1])[:-3]
                    sunset = (str(dataDagen[0]["sunset"]).split("T")[1])[:-3]
                except Exception as e:
                    print("[TheWeather] sevendays: dagdata ontbreekt (SD):", e)
                    0+0
                if happydays.get("iconcode"):
                    losticon = happydays["iconcode"]
                dagenbefore = dataDagen[day]
                curtemp = int(dagenbefore["maxtemperature"])
                tempdiff = (int(dataDagen[day + 1]["maxtemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff*31
                yposline = (1200-(curtemp*31))-lineheight
                curtemp = int(dagenbefore["mintemperature"])
                tempdiff = (int(dataDagen[day + 1]["mintemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff*31
                yposline = (1200-(curtemp*31))-lineheight
                dayinfoblok += """
                    <widget name="bigWeerIcon1""" + str(day) + """" position="422,76" size="100,100" scale="1" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/iconbighd/""" + str(dataUrr) + """.png" zPosition="3" alphatest="blend"/>
                    <widget name="bigDirIcon1""" + str(day) + """" position="778,234" size="28,28" scale="1" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/""" + str(windkracht) + """.png" zPosition="1" alphatest="blend"/>
                    <widget name="dayIconSmall""" + str(day) + """" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/iconhd/""" + str(losticon) + """.png" position=\"""" + str(87 + (165 * day)) + """,328" size="48,48" scale="1" zPosition="3" alphatest="blend"/>
                    <widget render="Label" source="smallday2""" + str(day) + """" position=\"""" + str(92 + (165 * day)) + """,302" size="90,24" zPosition="3" valign="center" halign="left" font="Regular;22" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="maxtemp2""" + str(day) + """" position=\"""" + str(92 + (165 * day)) + """,376" size="60,36" zPosition="3" font="Regular;32" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2" />
                    <widget render="Label" source="minitemp2""" + str(day) + """" position=\"""" + str(160 + (165 * day)) + """,389" size="32,22" zPosition="3" valign="center" halign="left" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="weertype2""" + str(day) + """" position=\"""" + str(75 + (165 * day)) + """,410" size="138,54" zPosition="3" valign="center" halign="center" font="Regular;16" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="sunriselab" position="416,248" size="200,40" zPosition="3" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/iconhd/sunupdownhd.png" zPosition="3" position="426,206" size="80,40" scale="1" alphatest="blend"/>"""
                dataUrr = dataDagen[day]["hours"]
                self["bigWeerIcon1" + str(day)] = Pixmap()
                self["bigDirIcon1" + str(day)] = Pixmap()
                self["smallday2" + str(day)] = StaticText()
                self["maxtemp2" + str(day)] = StaticText()
                self["minitemp2" + str(day)] = StaticText()
                self["weertype2" + str(day)] = StaticText()
                self["sunriselab" + str(day)] = StaticText()
                for slotIdx in range(0, 8):
                    code = dataUrr[slotIdx]["iconcode"] if slotIdx < len(dataUrr) else "na"
                    dayinfoblok += """<widget name="dayIcon""" + str(day) + str(slotIdx) + """" position=\"""" + str(80 + (144 * slotIdx)) + """,494" size="48,48" scale="1" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/iconhd/""" + code + """.png" zPosition="1" alphatest="blend"/>"""

            for uur in range(0, 8):
                slotNr = uur
                dayinfoblok += """<widget name="vlakuur""" + str(slotNr) + """" position=\"""" + str(64 + (144 * slotNr)) + """,489" size="129,205" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/patches/vlak_uursd.png" zPosition="0" alphatest="blend"/>"""
                dayinfoblok += """
                    <widget render="Label" source="dayhour3""" + str(uur) + """" position=\"""" + str(124 + (144 * uur)) + """,506" size="60,28" zPosition="3" valign="center" halign="right" font="Regular;22" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="daytemp3""" + str(uur) + """" position=\"""" + str(80 + (144 * uur)) + """,540" size="120,36" zPosition="3" valign="center" halign="left" font="Regular;32" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="sunpercent3""" + str(uur) + """" position=\"""" + str(112 + (144 * uur)) + """,580" size="82,21" zPosition="3" valign="center" halign="left" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="daypercent3""" + str(uur) + """" position=\"""" + str(112 + (144 * uur)) + """,606" size="80,20" zPosition="3" valign="center" halign="left" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="hrdayper3""" + str(uur) + """" position=\"""" + str(112 + (144 * uur)) + """ ,632" size="80,20" zPosition="3" valign="center" halign="left" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="dayspeed3""" + str(uur) + """" position=\"""" + str(112 + (144 * uur)) + """,658" size="82,21" zPosition="3" valign="center" halign="left" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="sunicon""" + str(uur) + """" position=\"""" + str(76 + (144 * uur)) + """,578" size="24,24" zPosition="3" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/sunpchd.png" scale="1" alphatest="blend"/>
                    <widget name="rainicon""" + str(uur) + """" position=\"""" + str(77 + (144 * uur)) + """,605" size="20,20" zPosition="3" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/rainhd.png" scale="1" alphatest="blend"/>
                    <widget name="rhicon""" + str(uur) + """" position=\"""" + str(79 + (144 * uur)) + """,632" size="16,20" zPosition="3" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/rhhd.png" scale="1" alphatest="blend"/>
                    <widget name="windicon""" + str(uur) + """" position=\"""" + str(79 + (144 * uur)) + """,656" size="25,25" zPosition="3" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/turbinehd.png" scale="1" alphatest="blend"/>"""
                self["vlakuur" + str(uur)] = Pixmap()
                self["sunicon" + str(uur)] = Pixmap()
                self["rainicon" + str(uur)] = Pixmap()
                self["rhicon" + str(uur)] = Pixmap()
                self["windicon" + str(uur)] = Pixmap()
                self["dayhour3" + str(uur)] = StaticText()
                self["daytemp3" + str(uur)] = StaticText()
                self["sunpercent3" + str(uur)] = StaticText()
                self["daypercent3" + str(uur)] = StaticText()
                self["hrdayper3" + str(uur)] = StaticText()
                self["dayspeed3" + str(uur)] = StaticText()
            skin = """
                    <screen name="sevenday" title="seven" flags="wfNoBorder" position="center,center" size="1280,720">
                    <widget name="bgpic" position="0,0" size="1280,720" zPosition="-1" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/backgroundsd.png" position="center,center" size="1280,720" zPosition="0" alphatest="blend"/>
                    <widget source="global.CurrentTime" render="Label" position="1091,12" size="150,55" transparent="1" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                    <widget source="global.CurrentTime" render="Label" position="941,32" size="300,55" transparent="1" zPosition="1" font="Regular;16" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                    <widget name="updateTime" position="1051,694" size="190,24" zPosition="3" font="Regular;18" halign="right" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="yellowdot" position="184,307" size="24,24" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yeldot.png" zPosition="3" alphatest="blend"/>
                    <widget render="Label" source="city1" position="405,37" size="470,42" zPosition="3" valign="center" halign="center" font="Regular;32" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="bigtemp1" position="565,88" size="235,76" zPosition="3" valign="center" halign="left" font="Regular;72" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="bigweathertype1" position="565,208" size="320,30" zPosition="3" valign="center" halign="left" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="GevoelsTemp1" position="565,176" size="236,30" zPosition="3" valign="center" halign="left" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="winddir1" position="565,240" size="230,30" zPosition="3" valign="center" halign="left" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="weatheralertbg1"   position="877,162"  size="398,96"  zPosition="2" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/alert/vlak_alertsd.png" alphatest="on"/>
                    <widget name="weatheralerticon1" position="883,165"  size="42,42"   zPosition="4" alphatest="blend" transparent="1"/>
                    <widget name="weatheralert1" position="948,165" size="317,42" zPosition="3" valign="center" halign="left" font="Regular;32" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>""" + peocpicsd + dayinfoblok + """
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/menubuttons.png" position="949,29" size="169,36" zPosition="3" alphatest="blend" scale="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red18.png" position="65,698" size="18,18" alphatest="blend"/>
                    <widget name="key_red" position="88,694" size="270,24" zPosition="3" font="Regular;22" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" shadowColor="black" shadowOffset="-2,-2" transparent="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/green18.png" position="353,698" size="18,18" alphatest="blend"/>
                    <widget name="key_green" position="376,694" size="270,24" zPosition="3" font="Regular;22" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" shadowColor="black" shadowOffset="-2,-2" transparent="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow18.png" position="641,698" size="18,18" alphatest="blend"/>
                    <widget name="key_yellow" position="664,694" size="270,24" zPosition="3" font="Regular;22" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" shadowColor="black" shadowOffset="-2,-2" transparent="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/blue18.png" position="929,698" size="18,18" alphatest="blend"/>
                    <widget name="key_blue" position="952,694" size="270,24" zPosition="3" font="Regular;22" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" shadowColor="black" shadowOffset="-2,-2" transparent="1"/>
                    </screen>"""

        self["city1"] = StaticText()
        self["city1"].text = str(citynamedisplay)
        self["temptrend"] = Pixmap()
        for day in range(0, 7):
            self["dayIconSmall" + str(day)] = Pixmap()
        self["bigtemp1"] = StaticText()
        self["bigweathertype1"] = StaticText()
        self["GevoelsTemp1"] = StaticText()
        self["winddir1"] = StaticText()
        self["weatheralertbg1"] = Pixmap()
        self["weatheralerticon1"] = Pixmap()
        self["weatheralert1"] = Label("")
        self["updateTime"] = Label("")
        if _weatherFetchTime:
            self["updateTime"].setText(_("Updated: ") + time.strftime("%H:%M", time.localtime(_weatherFetchTime)))
        self["yellowdot"] = MovingPixmap()
        self["bgpic"] = Pixmap()
        self["key_red"] = Label(_("Exit"))
        self["key_green"] = Label(_("Hour step"))
        self["key_yellow"] = Label(_("Radar"))
        self["key_blue"] = Label(_("Compare"))
        try:
            self.picload = ePicLoad()
            self._picload_conn = safeSignalConnect(self.picload.PictureData, self.bgPictureLoaded)
            self.loadBackground()
        except Exception as e:
            print("TheWeather: ePicLoad niet beschikbaar, standaard achtergrond:", e)
            self.picload = None
        for uur in range(0, 8):
            self["dayhour3" + str(uur)] = StaticText()
            self["dayhour3" + str(uur)].text = "00h"
            self["daytemp3" + str(uur)] = StaticText()
            self["daytemp3" + str(uur)].text = "--" + DEG + "C"
            self["sunpercent3" + str(uur)] = StaticText()
            self["sunpercent3" + str(uur)].text = "--%"
            self["daypercent3" + str(uur)] = StaticText()
            self["daypercent3" + str(uur)].text = "--%"
            self["hrdayper3" + str(uur)] = StaticText()
            self["hrdayper3" + str(uur)].text = "--%"
            self["dayspeed3" + str(uur)] = StaticText()
            self["dayspeed3" + str(uur)].text = "--Km/h"
            for day in range(0, 7):
                self["dayIcon" + str(day) + str(uur)] = Pixmap()
                self["dayIcon" + str(day) + str(uur)].hide()
        dataDagen = weatherData["days"]
        for day in range(1, 8):
            dagen = dataDagen[day-1]
            hasData = bool(dagen) and (dagen.get("iconcode") or dagen.get("maxtemperature") or dagen.get("mintemperature"))

            self["smallday2" + str(day-1)] = StaticText()
            self["maxtemp2" + str(day-1)] = StaticText()
            self["minitemp2" + str(day-1)] = StaticText()
            self["weertype2" + str(day-1)] = StaticText()

            if not hasData:
                self["smallday2" + str(day-1)].text = ""
                self["maxtemp2" + str(day-1)].text = ""
                self["minitemp2" + str(day-1)].text = ""
                self["weertype2" + str(day-1)].text = ""
                self["bigWeerIcon1" + str(day-1)].hide()
                self["bigDirIcon1" + str(day-1)].hide()
            else:
                self["bigWeerIcon1" + str(day-1)].show()
                self["bigDirIcon1" + str(day-1)].show()

                iconclass = "na"
                if dagen.get("iconcode"):
                    iconclass = dagen["iconcode"]
                info1 = ""
                info2 = ""
                info3 = ""
                if dagen.get("date"):
                    dagen1 = dataDagen[day]
                    mydate = dagen1["date"][:-9]
                    unixtimecode = time.mktime(datetime.datetime(int(mydate[:4]), int(mydate[5:][:2]), int(mydate[8:][:2])).timetuple())
                    unixtimecode = unixtimecode-(86400)
                    info1 += _(str(strftime("%A", localtime(unixtimecode))).title()[:2])
                    info1 += str(strftime(" %d", localtime(unixtimecode)))
                if dagen.get("mintemp"):
                    info2 += '{:>2}'.format(str("%.0f" % dagen["mintemp"])) + DEG + _unitC()
                elif dagen.get("mintemperature"):
                    info2 += '{:>2}'.format(str("%.0f" % dagen["mintemperature"])) + DEG + _unitC()
                if dagen.get("maxtemp"):
                    info3 += '{:>2}'.format(str("%.0f" % dagen["maxtemp"])) + DEG + _unitC()
                elif dagen.get("maxtemperature"):
                    info3 += '{:>2}'.format(str("%.0f" % dagen["maxtemperature"])) + DEG + _unitC()

                self["smallday2" + str(day-1)].text = info1
                self["maxtemp2" + str(day-1)].text = info3
                self["minitemp2" + str(day-1)].text = info2
                self["weertype2" + str(day-1)].text = icontotext(iconclass)

            self["sunriselab"] = StaticText()
            self["sunriselab"].text = sunrise+" - "+sunset
            self["myActionMap"] = ActionMap(["SetupActions", "MenuActions", "ColorActions"], {"menu": self.KeyMenu, "left": self.left, "right": self.right, "cancel": self.cancel, "red": self.cancel, "ok": self.fourteendays, "green": self.toggleHourStep, "yellow": self.openRadar, "blue": self.openTwoLocations}, -1)
            if _unitC():
                import re
                def _fixDayTemp(m):
                    tag = m.group(0)
                    if 'source="maxtemp2' in tag:
                        return tag.replace('size="90,54"', 'size="120,54"', 1)
                    n = int(re.search(r'source="minitemp2(\d+)"', tag).group(1))
                    return re.sub(r'position="\d+,(\d+)"', lambda z: 'position="%d,%s"' % (250 + 248 * n, z.group(1)), tag, count=1)
                skin = re.sub(r'<widget render="Label" source="(?:max|mini)temp2\d+"[^>]*/>', _fixDayTemp, skin)            
            self.skin = scaleSkin(skin)
            self.updateFrameselect()
        
        self["sunMoonActions"] = ActionMap(["EPGSelectActions"], {"info": self.openSunMoon}, -1)        
        self["locationActions"] = ActionMap(["DirectionActions"], {"up": self.prevLocation, "down": self.nextLocation}, -1)        
        self.alertFixTimer = eTimer()
        self._alertFixTimer_conn = safeTimerCallback(self.alertFixTimer, self.updateFrameselect)
        self.alertFixTimer.start(200, True)
        # MeteoAlarm: fetch in the background and refresh the alert line when the data arrives
        self._maSeen = _maStamp[0]
        self._maPolls = 0
        self.maTimer = eTimer()
        self._maTimer_conn = safeTimerCallback(self.maTimer, self._maPoll)
        self.onClose.append(self.maTimer.stop)
        if config.plugins.TheWeather.maCountry.value != "off":
            meteoalarmRefresh()
            self.maTimer.start(1000, False)
        self._autoRefreshClosed = False
        self._needsReopen = False
        self._refreshBusy = False
        self._refreshResult = None
        self._refreshThread = None
        self._refreshCheckTimer = eTimer()
        self._refreshCheckConn = safeTimerCallback(self._refreshCheckTimer, self._autoRefreshCheck)
        self._refreshPollTimer = eTimer()
        self._refreshPollConn = safeTimerCallback(self._refreshPollTimer, self._autoRefreshPoll)
        self._switchResult = None
        self._switchTarget = None
        self._oldUpdateText = ""
        self._switchPollTimer = eTimer()
        self._switchPollConn = safeTimerCallback(self._switchPollTimer, self._switchPoll)
        self.onClose.append(self._switchPollTimer.stop)        
        self._refreshCheckTimer.start(60 * 1000, False)
        self.onClose.append(self._stopAutoRefresh)
        self._idleTimer = eTimer()
        self._idleConn = safeTimerCallback(self._idleTimer, self._startCycle)
        self._cycleTimer = eTimer()
        self._cycleConn = safeTimerCallback(self._cycleTimer, self._cycleStep)
        self.onExecBegin.append(self._resetIdle)
        self.onExecEnd.append(self._stopCycle)
        self.onClose.append(self._stopCycle)
        
    def _cleanupPicload(self):
        if hasattr(self, "timer") and self.timer:
            try:
                self.timer.stop()
            except Exception:
                pass
        if hasattr(self, "_picload_conn") and self._picload_conn:
            try:
                self._picload_conn.disconnect()
            except Exception:
                pass
            self._picload_conn = None
                
        if hasattr(self, "picload") and self.picload:
            try:
                self.picload.startDecode("")
            except Exception:
                pass
            try:
                del self.picload
            except Exception:
                pass
            self.picload = None
    
    def getSlotHours(self, day):
        global weatherData
        dataDagen = weatherData["days"]
        dataUrr = dataDagen[day]["hours"]
        result = []
        datacount = 0
        for data in dataUrr:
            if data.get("hour") is not None and ((data["hour"]-1) % self.hourStep) == 0:
                if datacount < 8:
                    result.append(data)
                    datacount += 1
        return result

    def toggleHourStep(self):
        self._resetIdle()        
        if self.hourStep == 1:
            self.hourStep = 2
        elif self.hourStep == 2:
            self.hourStep = 3
        else:
            self.hourStep = 1
        self.updateFrameselect()

    def updateFrameselect(self):
        if self.selected < 0:
            self.selected = 6
        elif self.selected > 6:
            self.selected = 0

        if sz_w > 1800:
            self["yellowdot"].moveTo(S(275 + (248 * self.selected)), S(463), 2)
        else:
            self["yellowdot"].moveTo(184 + (165 * self.selected), 307, 2)
        self["yellowdot"].startMoving()
        global weatherData
        dataDagen = weatherData["days"]

        dataPerUur = weatherData["days"][0]["hours"]
        self["bigtemp1"].setText("")
        self["bigweathertype1"].setText("")
        self["GevoelsTemp1"].setText("")
        self["winddir1"].setText("")
        try:
            self["bigtemp1"].setText('{:>4}'.format(str("%.1f" % dataPerUur[(0)]["temperature"])))
            self["GevoelsTemp1"].setText(_("Feels Like: ") + str("%.1f" % dataPerUur[(0)]["feeltemperature"]) + DEG + "C")
            self["winddir1"].setText(_("Wind direction: ") + str(winddirtext(dataPerUur[(0)]["winddirection"])))
            self["bigweathertype1"].setText(icontotext(str(dataPerUur[(0)]["iconcode"])))
        except Exception as e:
            print("[TheWeather] updateFrameselect: hoofdgegevens onvolledig:", e)
            0+0

        try:
            alertKleur, alertTekst = meteoalarmAlert()
            if not alertTekst:
                alertKleur, alertTekst = localWeatherAlert(dataDagen[0])
        except Exception as e:
            alertKleur, alertTekst = "", ""
            print("updateFrameselect: error determining weather alert:", e)
        if alertTekst:
            kleurwaarde = {
                "yellow": gRGB(0xf2c200),
                "orange": gRGB(0xff8c00),
                "red":    gRGB(0xe02020),
                "blue":   gRGB(0x40a0ff),
            }.get(alertKleur, gRGB(0xffffff))
            self["weatheralert1"].setText(alertTekst)
            try:
                if self["weatheralert1"].instance is not None:
                    self["weatheralert1"].instance.setForegroundColor(kleurwaarde)
            except Exception as e:
                print("updateFrameselect: error setting weather alert color:", e)
            try:
                twee = "\n" in alertTekst
                hd = sz_w > 1800
                bgpad = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/alert/" + \
                        ("vlak_alert" if hd else "vlak_alertsd") + ("2" if twee else "") + ".png"
                if self["weatheralertbg1"].instance is not None:
                    self["weatheralertbg1"].instance.setPixmapFromFile(bgpad)
                lab = self["weatheralert1"].instance
                if lab is not None:
                    regels = alertTekst.count("\n") + 1
                    if hd:
                        lab.resize(eSize(S(470), S(144 if twee else 72)))
                        if regels >= 3:
                            fs = 36
                        elif regels == 2:
                            fs = 42
                        else:
                            fs = 48 if len(alertTekst) <= 19 else 40
                    else:
                        lab.resize(eSize(S(317), S(96 if twee else 48)))
                        if regels >= 3:
                            fs = 24
                        elif regels == 2:
                            fs = 28
                        else:
                            fs = 32 if len(alertTekst) <= 19 else 27
                    lab.setFont(gFont("Regular", S(fs)))
                
                if hd:
                    dy = 36 if twee else 0
                    bgxy, labxy = (1322, 240 - dy), (1430, 237 - dy)
                else:
                    dy = 24 if twee else 0
                    bgxy, labxy = (877, 162 - dy), (948, 160 - dy)
                if self["weatheralertbg1"].instance is not None:
                    if hd:
                        bgw, bgh = 588, (144 if twee else 72)
                    else:
                        bgw, bgh = 398, (96 if twee else 48)
                    self["weatheralertbg1"].instance.resize(eSize(S(bgw), S(bgh)))
                    self["weatheralertbg1"].instance.move(ePoint(S(bgxy[0]), S(bgxy[1])))
                if lab is not None:
                    lab.move(ePoint(S(labxy[0]), S(labxy[1])))            
            except Exception as e:
                print("updateFrameselect: error resizing alert:", e)
            
            try:
                if sz_w > 1800:
                    iconpad = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/alert/alert_" + alertKleur + ".png"
                else:
                    iconpad = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/alert/alert_" + alertKleur + "_sd.png"
                if self["weatheralerticon1"].instance is not None:
                    self["weatheralerticon1"].instance.setPixmapFromFile(iconpad)
                    self["weatheralerticon1"].show()
            except Exception as e:
                print("updateFrameselect: error loading alert icon:", e)
                self["weatheralerticon1"].hide()
            self["weatheralertbg1"].show()
        else:
            self["weatheralert1"].setText("")
            self["weatheralerticon1"].hide()
            self["weatheralertbg1"].hide()

        dataPerUur = weatherData["days"][self.selected]["hours"]
        self["bigWeerIcon1" + str(0)].show()
        self["bigDirIcon1" + str(0)].show()

        slotHours = self.getSlotHours(self.selected)

        for perUurUpdate in range(0, 8):
            for day in range(0, 7):
                self["dayIcon" + str(day) + str(perUurUpdate)].hide()
            self["vlakuur" + str(perUurUpdate)].hide()
            self["sunicon" + str(perUurUpdate)].hide()
            self["rainicon" + str(perUurUpdate)].hide()
            self["rhicon" + str(perUurUpdate)].hide()
            self["windicon" + str(perUurUpdate)].hide()

            slotHasData = perUurUpdate < len(slotHours)

            if slotHasData:
                self["dayIcon" + str(self.selected) + str(perUurUpdate)].show()
                self["vlakuur" + str(perUurUpdate)].show()
                self["sunicon" + str(perUurUpdate)].show()
                iconpath = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + icoonpath + "/iconhd/" + slotHours[perUurUpdate]["iconcode"] + ".png"
                                
                iconWidget = self["dayIcon" + str(self.selected) + str(perUurUpdate)]
                if iconWidget.instance is not None:
                    try:
                        iconWidget.instance.setPixmap(safeLoadPNG(iconpath))
                    except Exception as e:
                        print("[TheWeather] DEBUG icon ERROR hour=%s iconpath=%s error=%s" % (slotHours[perUurUpdate].get("hour"), iconpath, e))
                    
                self["rainicon" + str(perUurUpdate)].show()
                self["rhicon" + str(perUurUpdate)].show()
                self["windicon" + str(perUurUpdate)].show()

            try:
                if slotHasData:
                    entry = slotHours[perUurUpdate]
                    self["dayhour3" + str(perUurUpdate)].setText(str(entry["hour"]) + _("h"))
                    self["daytemp3" + str(perUurUpdate)].setText('{:>2}'.format(str("%.0f" % entry["temperature"])) + DEG + "C")
                    self["daypercent3" + str(perUurUpdate)].setText(str(entry["precipitation"]) + "%")
                    self["dayspeed3" + str(perUurUpdate)].setText(str(entry["windspeed"]) + _("Km/h"))
                    self["sunpercent3" + str(perUurUpdate)].setText(str(entry["sunshine"]) + "%")
                    self["hrdayper3" + str(perUurUpdate)].setText(str(entry["humidity"]) + "%")
                else:
                    self["dayhour3" + str(perUurUpdate)].setText("")
                    self["daytemp3" + str(perUurUpdate)].setText("")
                    self["daypercent3" + str(perUurUpdate)].setText("")
                    self["dayspeed3" + str(perUurUpdate)].setText("")
                    self["sunpercent3" + str(perUurUpdate)].setText("")
                    self["hrdayper3" + str(perUurUpdate)].setText("")
            except Exception as e:
                print("[TheWeather] updateFrameselect: eerste key-variant mislukt:", e)
                try:
                    if slotHasData:
                        entry = slotHours[perUurUpdate]
                        self["dayhour3" + str(perUurUpdate)].setText(str(entry["hour"]) + _("h"))
                        self["daytemp3" + str(perUurUpdate)].setText('{:>2}'.format(str("%.0f" % entry["temperature"])) + DEG + "C")
                        self["daypercent3" + str(perUurUpdate)].setText(str(entry["precipitation"]) + "%")
                        self["dayspeed3" + str(perUurUpdate)].setText(str(entry["windspeed"]) + _("Km/h"))
                        self["sunpercent3" + str(perUurUpdate)].setText(str(entry["sunshine"]) + "%")
                        self["hrdayper3" + str(perUurUpdate)].setText(str(entry["humidity"]) + "%")
                    else:
                        self["dayhour3" + str(perUurUpdate)].setText("")
                        self["daytemp3" + str(perUurUpdate)].setText("")
                        self["daypercent3" + str(perUurUpdate)].setText("")
                        self["dayspeed3" + str(perUurUpdate)].setText("")
                        self["sunpercent3" + str(perUurUpdate)].setText("")
                        self["hrdayper3" + str(perUurUpdate)].setText("")
                except Exception as e:
                    print("[TheWeather] updateFrameselect: beide key-varianten mislukt:", e)
                    self["dayIcon" + str(self.selected) + str(perUurUpdate)].hide()
                    self["vlakuur" + str(perUurUpdate)].hide()
                    self["sunicon" + str(perUurUpdate)].hide()
                    self["rainicon" + str(perUurUpdate)].hide()
                    self["rhicon" + str(perUurUpdate)].hide()
                    self["windicon" + str(perUurUpdate)].hide()

    def KeyMenu(self):
        self.session.open(localcityscreen)

    def left(self):
        self._resetIdle()
        self.selected -= 1
        self.updateFrameselect()

    def right(self):
        self._resetIdle()
        self.selected += 1
        self.updateFrameselect()

    def _idleSeconds(self):
        try:
            return int(config.plugins.TheWeather.autoCycle.value)
        except Exception:
            return 0

    def _stopCycle(self):
        for t in (self._idleTimer, self._cycleTimer):
            try:
                t.stop()
            except Exception:
                pass

    def _resetIdle(self):
        self._stopCycle()
        secs = self._idleSeconds()
        if secs > 0:
            self._idleTimer.start(secs * 1000, True)

    def _startCycle(self):
        # first step: go to the next day, starting with the 1-hour step
        self.hourStep = 1
        self.selected += 1
        self.updateFrameselect()
        self._cycleTimer.start(10 * 1000, False)

    def _cycleStep(self):
        try:
            if self.hourStep < 3:
                self.hourStep += 1
            else:
                self.hourStep = 1
                self.selected += 1
            self.updateFrameselect()
        except Exception as e:
            print("[TheWeather] auto cycle error:", e)
            self._stopCycle()
        
    def fourteendays(self):
        self.session.open(fourteen)

    def _maPoll(self):
        self._maPolls += 1
        if _maStamp[0] != self._maSeen:
            self._maSeen = _maStamp[0]
            self.maTimer.stop()
            self.updateFrameselect()
        elif self._maPolls >= 30:
            self.maTimer.stop()

    def openSunMoon(self):
        self.session.open(SunMoonScreen)

    def loadBackground(self):
        global backgroundpath, icoonpath, backgroundAutoWeather
        if not hasattr(self, 'picload') or self.picload is None:
            return
        if backgroundAutoWeather:
            bgfile = getAutoWeatherBackground()
        elif backgroundpath and os.path.exists(backgroundpath):
            bgfile = backgroundpath
        else:
                bgfile = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/backgroundhd.png"
        if bgfile == getattr(self, "_bgFile", None):
            return      # same picture already shown (e.g. after a location switch)
        self._bgFile = bgfile
        print("[TheWeather] loadBackground: START decode", bgfile)
        try:
            if sz_w > 1800:
                self.picload.setPara([S(1920), S(1080), 1, 1, False, 1, "#ff000000"])
            else:
                self.picload.setPara([1280, 720, 1, 1, False, 1, "#ff000000"])
            self.picload.startDecode(bgfile)
        except Exception as e:
            print("loadBackground: error loading background:", e)

    def bgPictureLoaded(self, picInfo=None):
        if getattr(self, "_closed", False):
            return
        if not hasattr(self, 'picload') or self.picload is None:
            return
        try:
            ptr = self.picload.getData()
            if ptr is not None and self["bgpic"].instance is not None:
                self["bgpic"].instance.setPixmap(ptr)
                self["bgpic"].show()
        except Exception as e:
            print("bgPictureLoaded: error:", e)

    def openRadar(self):
        global lockaaleStad, citynamedisplay
        lat, lon = getCoordsFromEntry(lockaaleStad)
        if lat is not None and lon is not None:
            self.session.open(RadarScreen, lat=lat, lon=lon, zoom=7, cityname=citynamedisplay) #map zoom
        else:
            self.session.open(MessageBox, _("No radar coordinates for this location.\nRemove and re-add it via search to enable radar."), MessageBox.TYPE_INFO)
    
    def openTwoLocations(self):
        self.session.open(twolocations)

    def backgroundPickerCallback(self, changed=None):
        
        if changed:
            self.loadBackground()

    def _stopAutoRefresh(self):
        self._autoRefreshClosed = True
        self._refreshCheckTimer.stop()
        self._refreshPollTimer.stop()

    def _autoRefreshCheck(self):
        if self._autoRefreshClosed or self._refreshBusy:
            return
        if self.session.current_dialog is not self:
            return
        if self._needsReopen:
            self._needsReopen = False
            self._reopenNow()
            return
        if not _weatherFetchTime or not lockaaleStad:
            return
        if time.time() - _weatherFetchTime < _autoRefreshSeconds():
            return
        self._refreshBusy = True
        self._refreshResult = None
        self._refreshThread = threading.Thread(target=self._autoRefreshWorker, args=(lockaaleStad,))
        self._refreshThread.daemon = True
        self._refreshThread.start()
        self._refreshPollTimer.start(500, False)

    def _autoRefreshWorker(self, loc):
        try:
            prefetchWeather(loc)
            self._refreshResult = True
        except Exception as e:
            print("[TheWeather] auto-refresh mislukt:", e)
            self._refreshResult = False

    def _autoRefreshPoll(self):
        if self._refreshResult is None:
            return
        self._refreshPollTimer.stop()
        ok = self._refreshResult
        self._refreshResult = None
        self._refreshBusy = False
        if not ok or self._autoRefreshClosed:
            return
        if self.session.current_dialog is self:
            self._reopenNow()
        else:
            self._needsReopen = True

    # ---- UP/DOWN: cycle through the favourite locations ----
    def prevLocation(self):
        self._switchLocation(-1)

    def nextLocation(self):
        self._switchLocation(1)

    def _switchLocation(self, step):
        locs = [x.strip() for x in SavedLokaleWeer if x.strip()]
        if len(locs) < 2 or self._refreshBusy:
            return
        self._resetIdle()
        cur = (lockaaleStad or "").strip()
        try:
            idx = locs.index(cur)
        except ValueError:
            idx = -1 if step > 0 else 0
        newLoc = locs[(idx + step) % len(locs)]
        if weatherCacheIsFresh(newLoc):
            self._openLocation(newLoc)
            return
        self._oldUpdateText = self["updateTime"].getText()
        self["updateTime"].setText(_("Loading..."))
        self._refreshBusy = True
        self._switchTarget = newLoc
        self._switchResult = None
        t = threading.Thread(target=self._switchWorker, args=(newLoc,))
        t.daemon = True
        t.start()
        self._switchPollTimer.start(300, False)

    def _switchWorker(self, loc):
        try:
            prefetchWeather(loc)
            self._switchResult = True
        except Exception as e:
            print("[TheWeather] switch location failed:", e)
            self._switchResult = False

    def _switchPoll(self):
        if self._switchResult is None:
            return
        self._switchPollTimer.stop()
        ok = self._switchResult
        self._switchResult = None
        self._refreshBusy = False
        if self._autoRefreshClosed:
            return
        if ok:
            self._openLocation(self._switchTarget)
        else:
            self["updateTime"].setText(self._oldUpdateText)
            self.session.open(MessageBox, _("Download error: No response try again"), MessageBox.TYPE_INFO, timeout=3)

    def _openLocation(self, loc):
        if not getLocWeer(loc):
            return
        try:
            if not PY3 and not isinstance(loc, unicode):
                loc = loc.decode("utf-8", "ignore")
            with io.open(CFG_DIR + "/TheWeather_last.cfg", "w", encoding="utf-8") as f:
                f.write(loc)
        except Exception as e:
            print("[TheWeather] save last location failed:", e)
        self.refreshData()

    def _reopenNow(self):
        
        if not weatherCacheIsFresh(lockaaleStad) or not getLocWeer(lockaaleStad):
            return
        self.refreshData()

    # ---- refresh the screen with new weather data, without closing it ----
    def _setPix(self, name, path):
        try:
            if self[name].instance is not None and os.path.exists(path):
                self[name].instance.setPixmap(safeLoadPNG(path))
        except Exception as e:
            print("[TheWeather] refreshData: pixmap %s failed: %s" % (name, e))

    def refreshData(self):
        global weatherData
        try:
            dataDagen = weatherData["days"]
            base = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + icoonpath
            self["city1"].text = str(citynamedisplay)
            if _weatherFetchTime:
                self["updateTime"].setText(_("Updated: ") + time.strftime("%H:%M", time.localtime(_weatherFetchTime)))
            # temperature trend arrow
            protemp = []
            try:
                for procdays in dataDagen:
                    for prochours in procdays["hours"]:
                        protemp.append(round(prochours["temperature"]))
                    if len(protemp) > 3:
                        break
            except Exception:
                pass
            if len(protemp) < 2 or protemp[0] == protemp[1]:
                peocpic = "tempeven.png"
            elif protemp[0] > protemp[1]:
                peocpic = "tempcold.png"
            else:
                peocpic = "temphot.png"
            self._setPix("temptrend", base + "/windhd/" + peocpic)
            # big weather icon, wind arrow, sunrise/sunset (first hour of today)
            try:
                h0 = dataDagen[0]["hours"][0]
                for day in range(0, 7):
                    self._setPix("bigWeerIcon1" + str(day), base + "/iconbighd/" + str(h0["iconcode"]) + ".png")
                    self._setPix("bigDirIcon1" + str(day), base + "/windhd/" + str(h0["winddirection"]) + ".png")
                sunrise = (str(dataDagen[0]["sunrise"]).split("T")[1])[:-3]
                sunset = (str(dataDagen[0]["sunset"]).split("T")[1])[:-3]
                self["sunriselab"].text = sunrise + " - " + sunset
            except Exception as e:
                print("[TheWeather] refreshData: today data incomplete:", e)
            # the 7 day blocks
            for day in range(1, 8):
                dagen = dataDagen[day - 1]
                hasData = bool(dagen) and (dagen.get("iconcode") or dagen.get("maxtemperature") or dagen.get("mintemperature"))
                if not hasData:
                    for key in ("smallday2", "maxtemp2", "minitemp2", "weertype2"):
                        self[key + str(day - 1)].text = ""
                    self["dayIconSmall" + str(day - 1)].hide()
                    continue
                self["dayIconSmall" + str(day - 1)].show()
                iconclass = dagen.get("iconcode") or "na"
                self._setPix("dayIconSmall" + str(day - 1), base + "/iconhd/" + str(iconclass) + ".png")
                info1 = info2 = info3 = ""
                if dagen.get("date"):
                    dagen1 = dataDagen[day]
                    mydate = dagen1["date"][:-9]
                    unixtimecode = time.mktime(datetime.datetime(int(mydate[:4]), int(mydate[5:][:2]), int(mydate[8:][:2])).timetuple()) - 86400
                    info1 = _(str(strftime("%A", localtime(unixtimecode))).title()[:2]) + str(strftime(" %d", localtime(unixtimecode)))
                tmin = dagen.get("mintemp") or dagen.get("mintemperature")
                tmax = dagen.get("maxtemp") or dagen.get("maxtemperature")
                if tmin is not None:
                    info2 = '{:>2}'.format(str("%.0f" % tmin)) + DEG + _unitC()
                if tmax is not None:
                    info3 = '{:>2}'.format(str("%.0f" % tmax)) + DEG + _unitC()
                self["smallday2" + str(day - 1)].text = info1
                self["maxtemp2" + str(day - 1)].text = info3
                self["minitemp2" + str(day - 1)].text = info2
                self["weertype2" + str(day - 1)].text = icontotext(iconclass)
        except Exception as e:
            print("[TheWeather] refreshData failed:", e)
        if self.picload:
            self.loadBackground()
        self.updateFrameselect()

    def exit(self):
        ClosePlugin()

    def cancel(self):
        ClosePlugin()


class fourteen(Screen):
    def __init__(self, session):
        Screen.__init__(self, session)
        AddNewScreen(self)
        self.onClose.append(lambda: RemoveScreen(self))
        global weatherData
        if sz_w > 1800:
            dayinfoblok = ""
            lines_size = {'-1.png': [122, 15], '-2.png': [122, 30], '-3.png': [122, 45], '-4.png': [122, 60], '-5.png': [122, 75], '-6.png': [122, 90], '-7.png': [122, 105], '-8.png': [122, 120], '-9.png': [122, 135], '-10.png': [122, 150], '-11.png': [122, 165], '-12.png': [122, 180], '-13.png': [122, 195], '-14.png': [122, 210], '-15.png': [122, 225], '0.png': [122, 5], '1.png': [122, 15], '2.png': [122, 30], '3.png': [122, 45], '4.png': [122, 60], '5.png': [122, 75], '6.png': [122, 90], '7.png': [122, 105], '8.png': [122, 120], '9.png': [122, 135], '10.png': [122, 150], '11.png': [122, 165], '12.png': [122, 180], '13.png': [122, 195], '14.png': [122, 210], '15.png': [122, 225], 'b-1.png': [122, 15], 'b-2.png': [122, 30], 'b-3.png': [122, 45], 'b-4.png': [122, 60], 'b-5.png': [122, 75], 'b-6.png': [122, 90], 'b-7.png': [122, 105], 'b-8.png': [122, 120], 'b-9.png': [122, 135], 'b-10.png': [122, 150], 'b-11.png': [122, 165], 'b-12.png': [122, 180], 'b-13.png': [122, 195], 'b-14.png': [122, 210], 'b-15.png': [122, 225], 'b0.png': [122, 5], 'b1.png': [122, 15], 'b2.png': [122, 30], 'b3.png': [122, 45], 'b4.png': [122, 60], 'b5.png': [122, 75], 'b6.png': [122, 90], 'b7.png': [122, 105], 'b8.png': [122, 120], 'b9.png': [122, 135], 'b10.png': [122, 150], 'b11.png': [122, 165], 'b12.png': [122, 180], 'b13.png': [122, 195], 'b14.png': [122, 210], 'b15.png': [122, 225]}
            dataDagen = weatherData["days"]
            maxheightshift = 2000
            for day in range(0, len(dataDagen)):
                dagenbefore = dataDagen[day]
                tempdiff = 0
                curtemp = int(round(dagenbefore["maxtemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiff = int(round(dataDagen[day + 1]["maxtemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff * 15
                yposline = (1200-(curtemp * 15))-lineheight
                yposline = (((yposline) + lineheight) - 12)
                if yposline < maxheightshift:
                    maxheightshift = yposline
            maxheightshift = 700-maxheightshift
            maxlowertemp = 0
            maxlowertempmover = 0
            for day in range(0, len(dataDagen)):
                dagenbefore = dataDagen[day]
                tempdiff = 0
                curtemp = int(round(dagenbefore["maxtemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiff = int(round(dataDagen[day + 1]["maxtemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff * 15
                yposline = (1200-(curtemp * 15))-lineheight
                rainamount = (int(float(dagenbefore["precipitationmm"]) * 2))
                if rainamount > 1 and rainamount < 10:
                    rainamount = 10
                if rainamount > 100:
                    rainamount = 100
                yposline = yposline + maxheightshift

                tempdiffcold = 0
                curtemp = int(round(dagenbefore["mintemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiffcold = int(round(dataDagen[day + 1]["mintemperature"]) - curtemp)
                lineheightcold = 0
                if tempdiffcold > 0:
                    lineheightcold = tempdiffcold * 15
                yposlinecold = (1200-(curtemp*15)) - lineheightcold
                yposlinecold = yposlinecold+maxheightshift
                thatdaymin = (yposlinecold + 15) + lineheightcold + 54  # take 60 if hight of the linetempmin-label is too low (HD)
                if thatdaymin > maxlowertemp:
                    maxlowertemp = thatdaymin
            if maxlowertemp > 1080:
                maxlowertempmover = maxlowertemp - 1080
            
            for day in range(0, len(dataDagen)):
                dagenbefore = dataDagen[day]
                tempdiff = 0
                curtemp = int(round(dagenbefore["maxtemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiff = int(round(dataDagen[day + 1]["maxtemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff * 15
                yposline = (1200-(curtemp * 15))-lineheight
                rainamount = (int(float(dagenbefore["precipitationmm"]) * 2))
                if rainamount > 1 and rainamount < 10:
                    rainamount = 10
                if rainamount > 100:
                    rainamount = 100
                yposline = yposline + maxheightshift

                tempdiffcold = 0
                curtemp = int(round(dagenbefore["mintemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiffcold = int(round(dataDagen[day + 1]["mintemperature"]) - curtemp)
                lineheightcold = 0
                if tempdiffcold > 0:
                    lineheightcold = tempdiffcold * 15
                yposlinecold = (1200-(curtemp*15)) - lineheightcold
                yposlinecold = yposlinecold+maxheightshift

                tempdiff = max(-15, min(15, tempdiff))
                tempdiffcold = max(-15, min(15, tempdiffcold))

                if day < (len(dataDagen) - 1):
                    linesize = """size="%s,%s\"""" % (lines_size[(str(tempdiff) + ".png")][0], lines_size[(str(tempdiff) + ".png")][1])
                    linesizeb = """size="%s,%s\"""" % (lines_size["b" + (str(tempdiffcold) + ".png")][0], lines_size[(str(tempdiffcold) + ".png")][1])
                    dayinfoblok += """
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/lines/""" + str(tempdiff) + """.png" position=\"""" + str((130 + (118 * day)) + 59) + """,""" + str(yposline) + """\" """+linesize+""" zPosition="10" transparent="0" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/lines/b""" + str(tempdiffcold) + """.png" position=\"""" + str((130 + (118 * day)) + 59) + """,""" + str(yposlinecold-maxlowertempmover) + """\" """+linesizeb+""" zPosition="10" transparent="0" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/lines/bar.png" position=\"""" + str((130 + (118 * day)) + 120) + """,140" size="10,900" zPosition="8" transparent="0" alphatest="blend"/>
                    """

                closedrainbar = int(round(rainamount/3)*3)
                dayinfoblok += """
                    <widget render="Label" source="regenval""" + str(day) + """" position=\"""" + str((134 + (118 * day)) + 0) + """,600" size="118,54" valign="center" halign="center" zPosition="20" font="Regular;25" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="windspeed""" + str(day) + """" position=\"""" + str((134 + (118 * day)) + 0) + """,429" size="118,66" valign="center" halign="center" zPosition="20" font="Regular;25" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>                    
                    <widget render="Label" source="regenvalunit""" + str(day) + """" position=\"""" + str((134 + (118 * day)) + 0) + """,600" size="118,54" valign="center" halign="center" zPosition="20" font="Regular;30" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/lines/rain_""" + str(closedrainbar) + """.png" position=\"""" + str((120 + (118 * day)) + 45) + """,""" + str((602) - closedrainbar) + """\" size="60,""" + str(closedrainbar) + """\" zPosition="12" transparent="0" alphatest="blend" scale="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/lines/rainstond.png" position=\"""" + str((110 + (118 * day)) + 45) + """,""" + str((600)) + """\" size="80,10" zPosition="15" transparent="0" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/lines/rdot.png" position=\"""" + str(((130 + (118 * day)) + 59)-12) + """,""" + str((((yposline) + lineheight)-12)) + """\" size="25,25" zPosition="10" transparent="0" alphatest="blend"/>
                    <widget name="bigWeerIcon1""" + str(day) + """" position=\"""" + str((130 + (118 * day)) + 28) + """,267" size="72,72" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/iconhd/""" + str(dagenbefore["iconcode"]) + """.png" zPosition="1" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/lines/bdot.png" position=\"""" + str(((130 + (118 * day)) + 59)-12) + """,""" + str(((yposlinecold) + lineheightcold)-12-maxlowertempmover) + """\" size="25,25" zPosition="10" transparent="0" alphatest="blend"/>
                    <widget name="wind""" + str(day) + """" position=\"""" + str((126 + (118 * day)) + 40) + """,370" size="56,56" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/""" + str(dagenbefore["winddirection"]) + """.png" zPosition="2" transparent="1" alphatest="blend"/>
                    <widget render="Label" source="dagvandeweek""" + str(day) + """" position=\"""" + str((134 + (118 * day)) + 0) + """,155" size="118,54" valign="center" halign="center" zPosition="15" font="Regular;45" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="datumvandeweek""" + str(day) + """" position=\"""" + str((134 + (118 * day)) + 0) + """,195" size="118,54" valign="center" halign="center" zPosition="15" font="Regular;30" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="linetempmax""" + str(day) + """" position=\"""" + str(((130 + (118 * day))-15) + 59) + """,""" + str(((yposline-45) + lineheight)) + """\" size="90,54" zPosition="15" font="Regular;30" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="linetempmin""" + str(day) + """" position=\"""" + str(((130 + (118 * day))-15) + 59) + """,""" + str((yposlinecold + 15) + lineheightcold-maxlowertempmover) + """\" size="90,54" zPosition="15" font="Regular;30" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    """
            skin = """
                    <screen name="fourteen" flags="wfNoBorder" position="center,center" size="1920,1080" title="fourteen">
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/bgbluhd.png" position="center,center" size="1920,1080" zPosition="0" alphatest="blend"/>
                    <widget source="global.CurrentTime" render="Label" position="1634,35" size="225,45" transparent="1" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                    <widget source="global.CurrentTime" render="Label" position="1409,74" size="450,37" transparent="1" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                    <widget render="Label" source="city1" position="608,44" size="705,64" zPosition="3" valign="center" halign="center" font="Regular;48" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" />
                    """ + dayinfoblok + """
                    </screen>"""

            for day in range(0, len(dataDagen)):
                dagenbefore = dataDagen[day]
                tempdiff = 0
                curtemp = int(round(dagenbefore["maxtemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiff = int(round(dataDagen[day + 1]["maxtemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff*15
                yposline = (1200-(curtemp*15))-lineheight
                rainamount = (int(float(dagenbefore["precipitationmm"])*2))
                if rainamount > 1 and rainamount < 10:
                    rainamount = 10
                if rainamount > 100:
                    rainamount = 100
                yposline = yposline+maxheightshift

                self["windspeed" + str(day)] = StaticText()
                self["windspeed" + str(day)].text = windspeed_with_beaufort(dagenbefore["windspeed"]).replace(" (", "\n(")
                self["regenval" + str(day)] = StaticText()
                self["regenval" + str(day)].text = str(dagenbefore["precipitationmm"]) + " mm"
                self["regenvalunit" + str(day)] = StaticText()
                self["regenvalunit" + str(day)].text = str("")
                curtempcold = int(round(dagenbefore["mintemperature"]))
                self["linetempmax" + str(day)] = StaticText()
                self["linetempmax" + str(day)].text = str(curtemp) + ((DEG + "C") if _unitC() else "")
                self["linetempmin" + str(day)] = StaticText()
                self["linetempmin" + str(day)].text = str(curtempcold) + ((DEG + "C") if _unitC() else "")
                if day < 14:

                    mydate = dagenbefore["date"][:-9]
                    unixtimecode = time.mktime(datetime.datetime(int(mydate[:4]), int(mydate[5:][:2]), int(mydate[8:][:2])).timetuple())
                    unixtimecode = unixtimecode
                    info1 = _(str(strftime("%A", localtime(unixtimecode))).title()[:2])
                    info2 = str(strftime("%d-%m", localtime(unixtimecode)))

                self["bigWeerIcon1" + str(day)] = Pixmap()
                self["wind" + str(day)] = Pixmap()
                self["city1"] = StaticText()
                self["city1"].text = str(citynamedisplay)
                self["dagvandeweek" + str(day)] = StaticText()
                self["dagvandeweek" + str(day)].text = str(info1).upper()
                self["datumvandeweek" + str(day)] = StaticText()
                self["datumvandeweek" + str(day)].text = str(info2)
        else:
            dayinfoblok = ""
            lines_size = {'-1.png': [82, 10], '-2.png': [82, 20], '-3.png': [82, 30], '-4.png': [82, 40], '-5.png': [82, 50], '-6.png': [82, 60], '-7.png': [82, 70], '-8.png': [82, 80], '-9.png': [82, 90], '-10.png': [82, 100], '-11.png': [82, 110], '-12.png': [82, 120], '-13.png': [82, 130], '-14.png': [82, 140], '-15.png': [82, 150], '0.png': [82, 3], '1.png': [82, 10], '2.png': [82, 20], '3.png': [82, 30], '4.png': [82, 40], '5.png': [82, 50], '6.png': [82, 60], '7.png': [82, 70], '8.png': [82, 80], '9.png': [82, 90], '10.png': [82, 100], '11.png': [82, 110], '12.png': [82, 120], '13.png': [82, 130], '14.png': [82, 140], '15.png': [82, 150], 'b-1.png': [82, 10], 'b-2.png': [82, 20], 'b-3.png': [82, 30], 'b-4.png': [82, 40], 'b-5.png': [82, 50], 'b-6.png': [82, 60], 'b-7.png': [82, 70], 'b-8.png': [82, 80], 'b-9.png': [82, 90], 'b-10.png': [82, 110], 'b-11.png': [82, 110], 'b-12.png': [82, 120], 'b-13.png': [82, 130], 'b-14.png': [82, 140], 'b-15.png': [82, 150], 'b0.png': [82, 3], 'b1.png': [82, 10], 'b2.png': [82, 20], 'b3.png': [82, 30], 'b4.png': [82, 40], 'b5.png': [82, 50], 'b6.png': [82, 60], 'b7.png': [82, 70], 'b8.png': [82, 80], 'b9.png': [82, 90], 'b10.png': [82, 100], 'b11.png': [82, 110], 'b12.png': [82, 120], 'b13.png': [82, 130], 'b14.png': [82, 140], 'b15.png': [82, 150]}
            dataDagen = weatherData["days"]
            maxheightshift = 1333
            for day in range(0, len(dataDagen)):
                dagenbefore = dataDagen[day]
                tempdiff = 0
                curtemp = int(round(dagenbefore["maxtemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiff = int(round(dataDagen[day + 1]["maxtemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff * 10
                yposline = (800 - (curtemp * 10))-lineheight
                yposline = (((yposline) + lineheight) - 12)
                if yposline < maxheightshift:
                    maxheightshift = yposline
            maxheightshift = 467 - maxheightshift
            
            maxlowertemp = 0
            maxlowertempmover = 0
            for day in range(0, len(dataDagen)):
                dagenbefore = dataDagen[day]
                tempdiff = 0
                curtemp = int(round(dagenbefore["maxtemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiff = int(round(dataDagen[day + 1]["maxtemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff * 10
                yposline = (800 - (curtemp * 10)) - lineheight
                rainamount = (int(float(dagenbefore["precipitationmm"]) * 2))
                if rainamount > 1 and rainamount < 10:
                    rainamount = 10
                if rainamount > 100:
                    rainamount = 100
                yposline = yposline+maxheightshift

                tempdiffcold = 0
                curtemp = int(round(dagenbefore["mintemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiffcold = int(round(dataDagen[day + 1]["mintemperature"]) - curtemp)
                lineheightcold = 0
                if tempdiffcold > 0:
                    lineheightcold = tempdiffcold * 10
                yposlinecold = (800-(curtemp*10)) - lineheightcold
                yposlinecold = yposlinecold + maxheightshift           
                thatdaymin = (yposlinecold + 10) + lineheightcold + 36  # take 40 if hight of the linetempmin-label is too low (SD)
                if thatdaymin > maxlowertemp:
                    maxlowertemp = thatdaymin
            if maxlowertemp > sz_h:
                maxlowertempmover = maxlowertemp- sz_h
            
            
            
            
            for day in range(0, len(dataDagen)):
                dagenbefore = dataDagen[day]
                tempdiff = 0
                curtemp = int(round(dagenbefore["maxtemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiff = int(round(dataDagen[day + 1]["maxtemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff * 10
                yposline = (800 - (curtemp * 10)) - lineheight
                rainamount = (int(float(dagenbefore["precipitationmm"]) * 2))
                if rainamount > 1 and rainamount < 10:
                    rainamount = 10
                if rainamount > 100:
                    rainamount = 100
                yposline = yposline+maxheightshift

                tempdiffcold = 0
                curtemp = int(round(dagenbefore["mintemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiffcold = int(round(dataDagen[day + 1]["mintemperature"]) - curtemp)
                lineheightcold = 0
                if tempdiffcold > 0:
                    lineheightcold = tempdiffcold * 10
                yposlinecold = (800-(curtemp*10)) - lineheightcold
                yposlinecold = yposlinecold + maxheightshift

                tempdiff = max(-15, min(15, tempdiff))
                tempdiffcold = max(-15, min(15, tempdiffcold))

                if day < (len(dataDagen) - 1):
                    linesize = """size="%s,%s\"""" % (lines_size[(str(tempdiff) + ".png")][0], lines_size[(str(tempdiff) + ".png")][1])
                    linesizeb = """size="%s,%s\"""" % (lines_size["b" + (str(tempdiffcold) + ".png")][0], lines_size[(str(tempdiffcold) + ".png")][1])
                    dayinfoblok += """
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/linessd/""" + str(tempdiff) + """.png" position=\"""" + str((86 + (79 * day)) + 39) + """,""" + str(yposline) + """\" """+linesize+""" zPosition="10" transparent="1" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/linessd/b""" + str(tempdiffcold) + """.png" position=\"""" + str((86 + (79 * day)) + 39) + """,""" + str(yposlinecold-maxlowertempmover) + """\" """+linesizeb+""" zPosition="10" transparent="1" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/linessd/bar.png" position=\"""" + str((86 + (79 * day)) + 80) + """,93" size="3,590" zPosition="8" transparent="0" alphatest="blend"/>
                    """

                closedrainbar = int(round(rainamount/3)*3)
                dayinfoblok += """
                    <widget render="Label" source="regenval""" + str(day) + """" position=\"""" + str((87 + (79 * day)) + 0) + """,400" size="79,36" valign="center" halign="center" zPosition="20" font="Regular;17" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="windspeed""" + str(day) + """" position=\"""" + str((87 + (79 * day)) + 0) + """,278" size="79,48" valign="center" halign="center" zPosition="20" font="Regular;16" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="regenvalunit""" + str(day) + """" position=\"""" + str((87 + (79 * day)) + 0) + """,400" size="79,36" valign="center" halign="center" zPosition="20" font="Regular;20" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/linessd/rain_""" + str(closedrainbar) + """.png" position=\"""" + str((77 + (79 * day)) + 30) + """,""" + str((405) - closedrainbar) + """\" size="40,""" + str(closedrainbar) + """\" zPosition="12" transparent="0" alphatest="blend" scale="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/linessd/rainstond.png" position=\"""" + str((64 + (79 * day)) + 30) + """,""" + str((400)) + """\" size="67,7" zPosition="15" transparent="0" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/linessd/rdot.png" position=\"""" + str(((87 + (79 * day)) + 39)-8) + """,""" + str((((yposline) + lineheight)-8)) + """\" size="18,18" zPosition="10" transparent="0" alphatest="blend"/>
                    <widget name="bigWeerIcon1""" + str(day) + """" position=\"""" + str((87 + (79 * day)) + 19) + """,178" size="48,48" scale="1" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/iconhd/""" + str(dagenbefore["iconcode"]) + """.png" zPosition="1" alphatest="blend"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/linessd/bdot.png" position=\"""" + str(((87 + (79 * day)) + 39)-8) + """,""" + str(((yposlinecold) + lineheightcold)-8-maxlowertempmover) + """\" size="18,18" zPosition="10" transparent="0" alphatest="blend"/>
                    <widget name="wind""" + str(day) + """" position=\"""" + str((87 + (79 * day)) + 27) + """,240" size="28,28" scale="1" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + icoonpath + """/windhd/""" + str(dagenbefore["winddirection"]) + """.png" zPosition="2" alphatest="blend"/>
                    <widget render="Label" source="dagvandeweek""" + str(day) + """" position=\"""" + str((87 + (79 * day)) + 0) + """,103" size="79,36" valign="center" halign="center" zPosition="15" font="Regular;30" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="datumvandeweek""" + str(day) + """" position=\"""" + str((87 + (79 * day)) + 0) + """,130" size="79,36" valign="center" halign="center" zPosition="15" font="Regular;20" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="linetempmax""" + str(day) + """" position=\"""" + str(((103 + (79 * day))-10) + 26) + """,""" + str(((yposline-35) + lineheight)) + """\" size="60,36" zPosition="15" font="Regular;20" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget render="Label" source="linetempmin""" + str(day) + """" position=\"""" + str(((106 + (79 * day))-10) + 26) + """,""" + str((yposlinecold + 10) + lineheightcold-maxlowertempmover) + """\" size="60,36" zPosition="15" font="Regular;20" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    """
            skin = """
                    <screen name="fourteen" flags="wfNoBorder" position="center,center" size="1280,720" title="fourteen">
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/bgbluhd.png" position="center,center" size="1280,720" scale="1" zPosition="0" alphatest="blend"/>
                    <widget source="global.CurrentTime" render="Label" position="1091,12" size="150,55" transparent="1" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                    <widget source="global.CurrentTime" render="Label" position="941,32" size="300,55" transparent="1" zPosition="1" font="Regular;16" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                    <widget render="Label" source="city1" position="406,30" size="470,43" zPosition="3" valign="center" halign="center" font="Regular;32" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" />
                    """ + dayinfoblok + """
                    </screen>"""
            for day in range(0, len(dataDagen)):
                dagenbefore = dataDagen[day]
                tempdiff = 0
                curtemp = int(round(dagenbefore["maxtemperature"]))
                if (day+1) < len(dataDagen):
                    tempdiff = int(round(dataDagen[day + 1]["maxtemperature"]) - curtemp)
                lineheight = 0
                if tempdiff > 0:
                    lineheight = tempdiff*10
                yposline = (800-(curtemp*10))-lineheight
                rainamount = (int(float(dagenbefore["precipitationmm"])*2))
                if rainamount > 1 and rainamount < 10:
                    rainamount = 10
                if rainamount > 100:
                    rainamount = 100
                yposline = yposline+maxheightshift

                self["windspeed" + str(day)] = StaticText()
                self["windspeed" + str(day)].text = windspeed_with_beaufort(dagenbefore["windspeed"]).replace(" (", "\n(")
                self["regenval" + str(day)] = StaticText()
                self["regenval" + str(day)].text = str(dagenbefore["precipitationmm"]) + " mm"
                self["regenvalunit" + str(day)] = StaticText()
                self["regenvalunit" + str(day)].text = str("")
                curtempcold = int(round(dagenbefore["mintemperature"]))
                self["linetempmax" + str(day)] = StaticText()
                self["linetempmax" + str(day)].text = str(curtemp)
                self["linetempmin" + str(day)] = StaticText()
                self["linetempmin" + str(day)].text = str(curtempcold)
                if day < 14:

                    mydate = dagenbefore["date"][:-9]
                    unixtimecode = time.mktime(datetime.datetime(int(mydate[:4]), int(mydate[5:][:2]), int(mydate[8:][:2])).timetuple())
                    unixtimecode = unixtimecode
                    info1 = _(str(strftime("%A", localtime(unixtimecode))).title()[:2])
                    info2 = str(strftime("%d-%m", localtime(unixtimecode)))

                self["bigWeerIcon1" + str(day)] = Pixmap()
                self["wind" + str(day)] = Pixmap()
                self["city1"] = StaticText()
                self["city1"].text = str(citynamedisplay)
                self["dagvandeweek" + str(day)] = StaticText()
                self["dagvandeweek" + str(day)].text = str(info1).upper()
                self["datumvandeweek" + str(day)] = StaticText()
                self["datumvandeweek" + str(day)].text = str(info2)
        self.session = session
        if _unitC():
            import re
            def _centerTempLabel(m):
                tag = m.group(0)
                tag = re.sub(r'position="(-?\d+),(-?\d+)"', lambda z: 'position="%d,%s"' % (int(z.group(1)) - 30, z.group(2)), tag, count=1)
                return tag[:-2].rstrip() + ' halign="center"/>'
            skin = re.sub(r'<widget render="Label" source="linetemp(?:max|min)\d+"[^>]*/>', _centerTempLabel, skin)        
        self.skin = scaleSkin(skin)
        self["myActionMap"] = ActionMap(["SetupActions"], {"ok": self.dayseven, "cancel": self.cancel, "red": self.exit}, -1)

    def _cleanupPicload(self):
        if hasattr(self, "_picload_conn") and self._picload_conn:
            try:
                self._picload_conn.disconnect()
            except Exception:
                pass
            self._picload_conn = None

        if hasattr(self, "picload") and self.picload:
            try:
                self.picload.startDecode("")
            except Exception:
                pass
            self.picload = None

    def bgPictureLoaded(self, picInfo=None):
        if hasattr(self, "picload") and self.picload:
            ptr = self.picload.getData()
            if ptr and "bgpic" in self:
                self["bgpic"].instance.setPixmap(ptr)

    def loadBackground(self):
        if self.picload:
            bg_path = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/backgroundhd.png"
            self.picload.setPara((S(1920), S(1080), 1, 1, False, 1, "#ff000000"))
            self.picload.startDecode(bg_path)

    def exit(self):
        if not _debounced():
            return
        self._cleanupPicload()
        RemoveScreen(self)
        self.close()

    def cancel(self):
        if not _debounced():
            return
        self._cleanupPicload()
        RemoveScreen(self)
        self.close()
    
    def dayseven(self):
        self.close()

class CitySearchKeyBoard(VirtualKeyBoard):
    def __init__(self, session, title=_("Enter cityname e.g. london"), text=""):
        VirtualKeyBoard.__init__(self, session, title=title, text=text)
        self.skinName = ["CitySearchKeyBoard"]
        classicKeyboard = False
        try:
            self["locale"]
        except KeyError:
            classicKeyboard = True
        for wname in ("prompt", "locale", "header", "key_red", "key_green", "key_yellow", "key_blue"):
            try:
                self[wname]
            except KeyError:
                self[wname] = Label("")

        if classicKeyboard:
            # old / DreamOS keyboard: size the screen to the key images of the active skin
            size = self._classicKbSize()
            if size:
                self.skin = self._buildKbSkin(size[0], size[1], True)
            else:
                self.skin = self._fixedKbSkin()
        else:
            # new keyboard (OpenATV): size the screen to the keys of the active skin
            self.skin = self._dynamicKbSkin()

        self["citysuggest"] = Label("")
        self.lastCheckedText = text
        self.searchResults = []

        self.suggestTimer = eTimer()
        self._suggestTimerConn = safeTimerCallback(self.suggestTimer, self.checkTextChanged)
        self.suggestTimer.start(400, False)

    def _fixedKbSkin(self):
        if sz_w > 1800:
            skin = """
                <screen name="CitySearchKeyBoard" position="center,center" size="1010,720" flags="wfNoBorder" title="Virtual keyboard">
                <widget name="prompt" position="15,10" size="980,30" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="text" position="15,45" size="980,50" font="Regular;34" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="list" position="15,105" size="980,350" selectionDisabled="1" transparent="1"/>
                <widget name="locale" position="15,465" size="900,25" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="citysuggest" position="15,495" size="980,210" font="Regular;28" foregroundColor="#00ffffff" backgroundColor="#00202020"/>
                </screen>"""
        else:
            skin = """
                <screen name="CitySearchKeyBoard" position="center,center" size="673,480" flags="wfNoBorder" title="Virtual keyboard">
                <widget name="prompt" position="10,7" size="653,20" font="Regular;16" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="text" position="10,30" size="653,33" font="Regular;22" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="list" position="10,70" size="653,233" selectionDisabled="1" transparent="1"/>
                <widget name="locale" position="10,310" size="600,17" font="Regular;12" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="citysuggest" position="10,330" size="653,140" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00202020"/>
                </screen>"""
        return scaleSkin(skin)

    def _dynamicKbSkin(self):
        # OpenATV sets self.width/self.height from the key images of the active skin;
        # the keyboard is 14 keys wide and 5 rows high
        r = sz_w / 1920.0
        try:
            kw = int(getattr(self, "width", 0)) or int(round(68 * r))
            kh = int(getattr(self, "height", 0)) or int(round(68 * r))
        except Exception:
            kw = kh = int(round(68 * r))
        return self._buildKbSkin(14 * kw, 5 * kh, False)

    def _classicKbSize(self):
        # old / DreamOS keyboard: every key is a skin image (vkey_*.png); the row height
        # comes from the skin (VirtualKeyBoardList); one list row per entry of keys_list
        try:
            from Tools.LoadPixmap import LoadPixmap
            from Tools.Directories import resolveFilename, SCOPE_CURRENT_SKIN
            cache = {}

            def pw(name):
                if name not in cache:
                    cache[name] = 0
                    for sub in ("skin_default/", ""):
                        path = resolveFilename(SCOPE_CURRENT_SKIN, sub + name)
                        if os.path.exists(path):
                            px = LoadPixmap(cached=True, path=path)
                            if px:
                                cache[name] = px.size().width()
                                break
                return cache[name]
            bg = pw("vkey_bg.png")
            if not bg:
                return None
            kh = 0
            try:
                from Screens.VirtualKeyBoard import VirtualKeyBoardList
                kh = int(VirtualKeyBoardList.itemHeight())
            except Exception:
                kh = 0
            if not kh:
                kh = int(round(45 * sz_w / 1280.0)) if sz_w > 1280 else 45
            special = {"EXIT": "vkey_esc.png", "BACKSPACE": "vkey_backspace.png", "CLEAR": "vkey_clr.png",
                       "SHIFT": "vkey_shift.png", "SPACE": "vkey_space.png", "OK": "vkey_ok.png"}
            rows = list(getattr(self, "keys_list", []) or []) + list(getattr(self, "shiftkeys_list", []) or [])
            if not rows:
                return None
            maxW = 0
            for row in rows:
                w = 0
                for key in row:
                    if key in special:
                        w += pw(special[key]) or kh
                    else:
                        w += bg
                maxW = max(maxW, w)
            nrows = max(len(getattr(self, "keys_list", []) or []), len(getattr(self, "shiftkeys_list", []) or []))
            return maxW, nrows * kh
        except Exception as e:
            print("[TheWeather] keyboard size detection failed:", e)
            return None

    def _buildKbSkin(self, listW, listH, classic):
        r = sz_w / 1920.0

        def R(v):
            return int(round(v * r))
        pad = R(15)
        listW = min(listW, sz_w - 4 * pad)
        listH = min(listH, R(700))
        innerW = max(listW, R(700))
        W = innerW + 2 * pad
        yList = R(105)
        xList = pad + (innerW - listW) // 2
        if classic:
            ySugg = yList + listH + R(10)
            H = ySugg + R(160) + pad
            return """
                <screen name="CitySearchKeyBoard" position="center,center" size="%d,%d" flags="wfNoBorder" title="Virtual keyboard">
                <widget name="header" position="%d,%d" size="%d,%d" font="Regular;%d" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="text" position="%d,%d" size="%d,%d" font="Regular;%d" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="list" position="%d,%d" size="%d,%d" selectionDisabled="1" transparent="1"/>
                <widget name="citysuggest" position="%d,%d" size="%d,%d" font="Regular;%d" foregroundColor="#00ffffff" backgroundColor="#00202020"/>
                </screen>""" % (
                W, H,
                pad, R(10), innerW, R(30), R(24),
                pad, R(45), innerW, R(50), R(34),
                xList, yList, listW, listH,
                pad, ySugg, innerW, R(160), R(28))
        yLocale = yList + listH + R(10)
        ySugg = yLocale + R(30)
        H = ySugg + R(160) + pad
        return """
                <screen name="CitySearchKeyBoard" position="center,center" size="%d,%d" flags="wfNoBorder" title="Virtual keyboard">
                <widget name="prompt" position="%d,%d" size="%d,%d" font="Regular;%d" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="text" position="%d,%d" size="%d,%d" font="Regular;%d" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="list" position="%d,%d" size="%d,%d" selectionDisabled="1" transparent="1"/>
                <widget name="locale" position="%d,%d" size="%d,%d" font="Regular;%d" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="citysuggest" position="%d,%d" size="%d,%d" font="Regular;%d" foregroundColor="#00ffffff" backgroundColor="#00202020"/>
                </screen>""" % (
            W, H,
            pad, R(10), innerW, R(30), R(24),
            pad, R(45), innerW, R(50), R(34),
            xList, yList, listW, listH,
            pad, yLocale, R(900), R(25), R(18),
            pad, ySugg, innerW, R(160), R(28))

    def buildSuggestionBar(self):
        try:
            VirtualKeyBoard.buildSuggestionBar(self)
        except Exception:
            pass

    def processSelect(self):
        VirtualKeyBoard.processSelect(self)

    def checkTextChanged(self):
        current = self["text"].getText()
        if current != self.lastCheckedText:
            self.lastCheckedText = current
            if len(current) >= 3:
                self.updateCitySuggestions(current)
            else:
                self["citysuggest"].setText("")
                self.searchResults = []

    def close(self, *args):
        self.suggestTimer.stop()
        VirtualKeyBoard.close(self, *args)

    def updateCitySuggestions(self, searchterm):
        try:
            headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/70.0.3538.77 Safari/537.36'}
            cookie_jar = cookielib.CookieJar()
            opener = urllib2.build_opener(urllib2.HTTPCookieProcessor(cookie_jar))
            urllib2.install_opener(opener)
            req = urllib2.Request("https://location.buienradar.nl/1.1/location/search?query=" + _urlQuote(searchterm), data=None, headers=headers)
            handler = urllib2.urlopen(req, timeout=8)
            antw = handler.read()
            self.searchResults = json.loads(antw)
        except Exception as e:
            print("[TheWeather] updateCitySuggestions error:", e)
            self.searchResults = []
        names = [r.get("name", "") + " (" + r.get("countrycode", "") + ")" for r in self.searchResults[:6]]
        text = "\n".join(names)
        if not PY3 and isinstance(text, unicode):
            text = text.encode("utf-8")
        self["citysuggest"].setText(text)

class localcityscreen(Screen):
    def __init__(self, session):
        if sz_w > 1800:
            skin = """
                    <screen name="startScreen" flags="wfNoBorder" position="center,center" size="1920,1080">
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,112" size="1920,3" zPosition="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,1010" size="1920,3" zPosition="1"/>
                    <widget source="global.CurrentTime" render="Label" position="1634,35" size="225,45" transparent="1" zPosition="3" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                    <widget source="global.CurrentTime" render="Label" position="1409,74" size="450,37" transparent="1" zPosition="3" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                    <widget source="session.VideoPicture" render="Pig" position="30,160" size="720,405" backgroundColor="#ff000000" zPosition="1"/>
                    <widget source="session.CurrentService" render="Label" position="30,125" size="720,36" zPosition="1" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" font="Regular;28" noWrap="1" valign="center" halign="center"><convert type="ServiceName">Name</convert></widget>
                    <widget name="list" position="840,225" size="975,630" scrollbarMode="showOnDemand" selectionPixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/list/list97563.png"/>\n
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red34.png" position="192,1022" size="34,34" alphatest="blend"/>
                    <widget name="key_red" position="242,1015" size="370,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/green34.png" position="628,1022" size="34,34" alphatest="blend"/>
                    <widget name="key_green" position="678,1015" size="370,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow34.png" position="1064,1022" size="34,34" alphatest="blend"/>
                    <widget name="key_yellow" position="1114,1015" size="370,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/blue34.png" position="1500,1022" size="34,34" alphatest="blend"/>
                    <widget name="key_blue" position="1550,1015" size="370,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="" position="85,45" size="1085,55" valign="center" halign="left" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="favor" position="85,45" size="1085,55" valign="center" halign="left" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="helpinfo" position="30,722" size="800,280" valign="top" halign="left" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>                    
                    <widget name="plaatsn" position="840,135" size="375,70" valign="center" halign="left" zPosition="1" font="Regular;63" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    </screen>"""

        else:
            skin = """
                    <screen name="startScreen" flags="wfNoBorder" position="center,center" size="1280,720">
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,88" size="1280,2" zPosition="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,630" size="1280,2" zPosition="1"/>
                    <widget source="global.CurrentTime" render="Label" position="1091,12" size="150,55" transparent="1" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                    <widget source="global.CurrentTime" render="Label" position="941,32" size="300,55" transparent="1" zPosition="1" font="Regular;16" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                    <widget source="session.VideoPicture" render="Pig" position="85,120" size="417,243" backgroundColor="#ff000000" zPosition="1"/>
                    <widget source="session.CurrentService" render="Label" position="85,93" size="417,32" zPosition="1" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" font="Regular;28" noWrap="1" valign="center" halign="center"><convert type="ServiceName">Name</convert></widget>
                    <widget name="list" position="630,156" size="650,420" scrollbarMode="showOnDemand" selectionPixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/list/list65043.png"/>\n
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red26.png" position="145,663" size="26,26" alphatest="blend"/>
                    <widget name="key_red" position="185,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/green26.png" position="420,663" size="26,26" alphatest="blend"/>
                    <widget name="key_green" position="460,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow26.png" position="695,663" size="26,26" alphatest="blend"/>
                    <widget name="key_yellow" position="735,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/blue26.png" position="970,663" size="26,26" alphatest="blend"/>
                    <widget name="key_blue" position="1010,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="favor" position="57,30" size="723,37" valign="center" halign="left" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="helpinfo" position="85,481" size="535,170" valign="top" halign="left" zPosition="1" font="Regular;20" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="plaatsn" position="630,90" size="250,47" valign="center" halign="left" zPosition="1" font="Regular;42" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    </screen>"""

        self.session = session
        Screen.__init__(self, session)
        self.skin = scaleSkin(skin)
        AddNewScreen(self)
        self.onClose.append(lambda: RemoveScreen(self))

        self["key_red"] = Label(_("Exit"))
        self["key_green"] = Label(_("Location +"))
        self["key_yellow"] = Label(_("Location -"))
        self["key_blue"] = Label(_("Settings"))
        self["favor"] = Label(_("Favorite Locations"))
        self.helpInfoDefault = _("Select city and:\n-Press Ok for Weather info\n-Press Menu for RainRadar\n-Press Info to rename")
        self["helpinfo"] = Label(self.helpInfoDefault)
        self["plaatsn"] = Label(_("Location:"))
        
        self.radarLoadTimer = eTimer()
        self._radarLoadTimerConn = safeTimerCallback(self.radarLoadTimer, self._openRadarDeferred)
        self.res = []
        
        global SavedLokaleWeer
        for x in SavedLokaleWeer:
            cleanmadecity = stripCoords(x).rsplit("-", 1)[0]
            if sz_w > 1800:
                self.res.append([x, MultiContentEntryText(pos=(0, 0), size=(960, 63), font=0, flags=RT_HALIGN_LEFT, text=cleanmadecity, color_sel=0x00D2D226)])
            else:
                self.res.append([x, MultiContentEntryText(pos=(0, 0), size=(590, 42), font=0, flags=RT_HALIGN_LEFT, text=cleanmadecity, color_sel=0x00D2D226)])
        self["list"] = MenuList(self.res, True, eListboxPythonMultiContent)
        if sz_w > 1800:
            self["list"].l.setItemHeight(63)
            self['list'].l.setFont(0, gFont("Regular", 50))
        else:
            self["list"].l.setItemHeight(42)
            self['list'].l.setFont(0, gFont("Regular", 33))
        self["list"].show()
        
        self["actions"] = ActionMap(["WizardActions", "MenuActions", "ShortcutActions"], {"ok": self.go, "back": self.cancel, "menu": self.openRadarForSelected}, -2)
        self["ColorActions"] = HelpableActionMap(self, "ColorActions", {"red": self.exit, "yellow": self.removeLoc, "green": self.addLoc, "blue": self.addcityinf}, -2)
        self["renameActions"] = ActionMap(["EPGSelectActions"], {"info": self.renameLoc}, -2)        

    def go(self):
        if len(SavedLokaleWeer) > 0:
            index = self["list"].getSelectedIndex()
            selecteddat = self.res[index][0]
            try:
                if getLocWeer(selecteddat.rstrip()):
                    file = open(CFG_DIR + "/TheWeather_last.cfg", "w")
                    file.write(selecteddat)
                    file.close()
                    self.session.open(sevendays)
                else:
                    self.session.open(MessageBox, _("Download error: Check spelling."), MessageBox.TYPE_INFO)
            except Exception as e:
                print("[TheWeather] localcityscreen: download mislukt:", e)
                self.session.open(MessageBox, _("Download error: No response try again"), MessageBox.TYPE_INFO)

    def openRadarForSelected(self):
        if len(SavedLokaleWeer) > 0:
            index = self["list"].getSelectedIndex()
            selecteddat = self.res[index][0]
            lat, lon = getCoordsFromEntry(selecteddat)
            if lat is not None and lon is not None:
                self.pendingRadarCoords = (lat, lon)
                self.pendingRadarCity = selecteddat.rsplit("-", 1)[0]
                self["helpinfo"].setText(_("Loading radar..."))
                self.radarLoadTimer.start(50, True)
            else:
                self.session.open(MessageBox, _("No radar coordinates for this location.\nRemove and re-add it to enable radar."), MessageBox.TYPE_INFO)

    def _openRadarDeferred(self):
        if hasattr(self, "pendingRadarCoords"):
            lat, lon = self.pendingRadarCoords
            self.session.openWithCallback(self._radarClosed, RadarScreen, lat=lat, lon=lon, zoom=7, cityname=self.pendingRadarCity)

    def _radarClosed(self, *args):
        self["helpinfo"].setText(self.helpInfoDefault)

    def addLoc(self):
        self.session.openWithCallback(self.onCityTyped, CitySearchKeyBoard, title=_("Enter cityname e.g. london"), text="")

    def removeLoc(self):
        if len(SavedLokaleWeer) > 0:
            index = self["list"].getSelectedIndex()
            SavedLokaleWeer.remove(SavedLokaleWeer[index])
            file = open(CFG_DIR + "/TheWeather.cfg", "w")
            for x in SavedLokaleWeer:
                file.write(safeStr(x) + "\n")
            file.close()
            self._cleanClose()

    def renameLoc(self):
        if len(SavedLokaleWeer) == 0:
            return
        self._renameIndex = self["list"].getSelectedIndex()
        current = stripCoords(SavedLokaleWeer[self._renameIndex]).rsplit("-", 1)[0]
        self.session.openWithCallback(self.onRenamed, VirtualKeyBoard, title=_("Rename location"), text=current)

    def onRenamed(self, newname=None):
        if newname is None:
            return
        newname = safeStr(newname).replace("|", " ").strip()
        old = safeStr(SavedLokaleWeer[self._renameIndex])
        head, sep, coords = old.partition("|")
        name, dash, cityid = head.rpartition("-")
        if not dash or not cityid.isdigit():
            self.session.open(MessageBox, _("This location cannot be renamed.\nRemove it and add it again via the search."), MessageBox.TYPE_INFO)
            return
        if not newname:
            return
        new = newname + "-" + cityid + sep + coords
        SavedLokaleWeer[self._renameIndex] = new
        file = open(CFG_DIR + "/TheWeather.cfg", "w")
        for x in SavedLokaleWeer:
            file.write(safeStr(x) + "\n")
        file.close()
        # keep the last used location in sync
        lastcfg = CFG_DIR + "/TheWeather_last.cfg"
        try:
            if os.path.exists(lastcfg) and readLines(lastcfg) and readLines(lastcfg)[-1].strip() == old:
                with open(lastcfg, "w") as f:
                    f.write(new)
        except Exception as e:
            print("[TheWeather] rename last.cfg error:", e)
        self._cleanClose()    
    
    def onCityTyped(self, searchterm=None):
        if not searchterm:
            return
        try:
            headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/70.0.3538.77 Safari/537.36'}
            cookie_jar = cookielib.CookieJar()
            opener = urllib2.build_opener(urllib2.HTTPCookieProcessor(cookie_jar))
            urllib2.install_opener(opener)
            req = urllib2.Request("https://location.buienradar.nl/1.1/location/search?query=" + _urlQuote(searchterm), data=None, headers=headers)
            handler = urllib2.urlopen(req, timeout=15)
            antw = handler.read()
            results = json.loads(antw)
        except Exception as e:
            print("[TheWeather] onCityTyped error:", e)
            results = []
        if not results:
            self.session.open(MessageBox, _("No matching cities found."), MessageBox.TYPE_INFO)
            return
        self.session.openWithCallback(self.onCityChosen, CitySuggestListScreen, results)

    def onCityChosen(self, chosen=None):
        if chosen is None:
            return

        loc = chosen.get("location") or {}
        entry = "%s-%s|%s|%s" % (chosen["name"], chosen["id"], loc.get("lat", ""), loc.get("lon", ""))
        global SavedLokaleWeer
        SavedLokaleWeer.append(entry)
        file = open(CFG_DIR + "/TheWeather.cfg", "w")
        for x in SavedLokaleWeer:
            file.write(safeStr(x) + "\n")
        file.close()
        self._cleanClose()

    def addcityinf(self):
        self.session.open(infoscreen)

    def _cleanClose(self):
        if hasattr(self, "radarLoadTimer") and self.radarLoadTimer:
            self.radarLoadTimer.stop()
        
        RemoveScreen(self)
        self.close()

    def exit(self):
        if not _debounced():
            return
        self._cleanClose()

    def cancel(self):
        if not _debounced():
            return
        self._cleanClose()

class CitySuggestListScreen(Screen):
    def __init__(self, session, results):
        Screen.__init__(self, session)
        AddNewScreen(self)
        self.onClose.append(lambda: RemoveScreen(self))
        self._results = results

        if sz_w > 1800:
            skin = """
                <screen name="CitySuggestListScreen" flags="wfNoBorder" position="center,center" size="1920,1080">
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,112" size="1920,3" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,1010" size="1920,3" zPosition="1"/>
                <widget source="session.VideoPicture" render="Pig" position="30,160" size="720,405" backgroundColor="#ff000000" zPosition="1"/>
                <widget source="session.CurrentService" render="Label" position="30,125" size="720,36" zPosition="1" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" font="Regular;28" noWrap="1" valign="center" halign="center"><convert type="ServiceName">Name</convert></widget>
                <widget source="global.CurrentTime" render="Label" position="1634,35" size="225,45" transparent="1" zPosition="3" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                <widget source="global.CurrentTime" render="Label" position="1409,74" size="450,37" transparent="1" zPosition="3" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                <widget name="list" position="840,225" size="975,630" scrollbarMode="showOnDemand" selectionPixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/list/list97563.png"/>\n
                <widget name="title" position="840,135" size="1000,70" valign="center" halign="left" zPosition="1" font="Regular;44" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red34.png" position="192,1022" size="34,34" alphatest="blend"/>
                <widget name="key_red" position="242,1015" size="370,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                </screen>"""
        else:
            skin = """
                <screen name="CitySuggestListScreen" flags="wfNoBorder" position="center,center" size="1280,720">
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,88" size="1280,2" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,630" size="1280,2" zPosition="1"/>
                <widget source="session.VideoPicture" render="Pig" position="85,120" size="417,243" backgroundColor="#ff000000" zPosition="1"/>
                <widget source="session.CurrentService" render="Label" position="85,93" size="417,32" zPosition="1" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" font="Regular;28" noWrap="1" valign="center" halign="center"><convert type="ServiceName">Name</convert></widget>
                <widget source="global.CurrentTime" render="Label" position="1091,12" size="150,55" transparent="1" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                <widget source="global.CurrentTime" render="Label" position="941,32" size="300,55" transparent="1" zPosition="1" font="Regular;16" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                <widget name="list" position="560,156" size="650,420" scrollbarMode="showOnDemand" selectionPixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/list/list65043.png"/>\n
                <widget name="title" position="557,90" size="620,47" valign="center" halign="left" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red26.png" position="145,663" size="26,26" alphatest="blend"/>
                <widget name="key_red" position="185,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                </screen>"""
        self.skin = scaleSkin(skin)

        self["title"] = Label(_("Choose a match:"))
        self["key_red"] = Label(_("Exit"))

        self.res = []
        base_counts = {}
        for r in results:
            base = "%s (%s)" % (r.get("name", ""), r.get("countrycode", ""))
            base_counts[base] = base_counts.get(base, 0) + 1

        seen_counts = {}
        for r in results:
            base = "%s (%s)" % (r.get("name", ""), r.get("countrycode", ""))
            loc = r.get("location", {}) or {}
            coords = " [%.2f, %.2f]" % (loc.get("lat", 0.0), loc.get("lon", 0.0))
            if base_counts[base] > 1:
                foad = r.get("foad", {}) or {}
                region = foad.get("name")
                if region:
                    label = "%s - %s%s" % (base, region, coords)
                else:
                    seen_counts[base] = seen_counts.get(base, 0) + 1
                    label = "%s (%d)%s" % (base, seen_counts[base], coords)
            else:
                label = base
            if not PY3 and isinstance(label, unicode):
                label = label.encode("utf-8")
            if sz_w > 1800:
                self.res.append([r, MultiContentEntryText(pos=(0, 0), size=(960, 63), font=0, flags=RT_HALIGN_LEFT, text=label, color_sel=0x00D2D226)])
            else:
                self.res.append([r, MultiContentEntryText(pos=(0, 0), size=(590, 42), font=0, flags=RT_HALIGN_LEFT, text=label, color_sel=0x00D2D226)])
        self["list"] = MenuList(self.res, True, eListboxPythonMultiContent)
        if sz_w > 1800:
            self["list"].l.setItemHeight(63)
            self['list'].l.setFont(0, gFont("Regular", 50))
        else:
            self["list"].l.setItemHeight(42)
            self["list"].l.setFont(0, gFont("Regular", 33))
        self["list"].show()

        self["actions"] = ActionMap(["WizardActions", "MenuActions", "ShortcutActions"], {"ok": self.selecteer, "back": self.annuleer, "red": self.annuleer}, -1)

    def selecteer(self):
        idx = self["list"].getSelectedIndex()
        if 0 <= idx < len(self._results):
            self.close(self._results[idx])
        else:
            self.close(None)

    def annuleer(self):
        self.close(None)

MOON_SYNODIC = 29.530588853
MOON_NEW_REF = 947182440  # new moon 2000-01-06 18:14 UTC

def _isoToMinutes(iso):
    try:
        t = str(iso).split("T")[1]
        return int(t[:2]) * 60 + int(t[3:5])
    except Exception:
        return None

def getSunInfo():
    try:
        days = weatherData["days"]
        sr = _isoToMinutes(days[0]["sunrise"])
        ss = _isoToMinutes(days[0]["sunset"])
    except Exception:
        return None
    if sr is None or ss is None:
        return None
    noon = (sr + ss) // 2
    info = {"rise": "%02d:%02d" % divmod(sr, 60), "set": "%02d:%02d" % divmod(ss, 60),
            "noon": "%02d:%02d" % divmod(noon, 60), "len": ss - sr, "delta": None, "sunshine": None}
    try:
        sr1 = _isoToMinutes(days[1]["sunrise"])
        ss1 = _isoToMinutes(days[1]["sunset"])
        if sr1 is not None and ss1 is not None:
            info["delta"] = (ss1 - sr1) - (ss - sr)
    except Exception:
        pass
    try:
        vals = []
        for h in days[0].get("hours", []):
            hr = int(h.get("hour", -1)) * 60
            if hr + 59 >= sr and hr <= ss and h.get("sunshine") is not None:
                vals.append(float(h["sunshine"]))
        if vals:
            info["sunshine"] = int(round(sum(vals) / len(vals)))
    except Exception:
        pass
    return info

def getSolsticeText():
    today = datetime.date.today()
    y = today.year
    for d, name in ((datetime.date(y, 6, 21), _("the longest day")),
                    (datetime.date(y, 12, 21), _("the shortest day")),
                    (datetime.date(y + 1, 6, 21), _("the longest day"))):
        diff = (d - today).days
        if diff == 0:
            return _("Today is ") + name
        if diff > 0:
            return _("Days until ") + name + ": %d" % diff
    return ""

def _sunTimesUTC(lat, lon, ts, elev):
    # Sunrise equation (NOAA/Wikipedia). Returns (rise, set) as UTC epoch seconds, or (None, None)
    try:
        rad = math.radians
        jd = ts / 86400.0 + 2440587.5
        n = math.floor(jd - 2451545.0 + 0.0008 + 0.5)
        jstar = n - lon / 360.0
        m = (357.5291 + 0.98560028 * jstar) % 360
        c = 1.9148 * math.sin(rad(m)) + 0.02 * math.sin(rad(2 * m)) + 0.0003 * math.sin(rad(3 * m))
        lam = (m + c + 180 + 102.9372) % 360
        jtransit = 2451545.0 + jstar + 0.0053 * math.sin(rad(m)) - 0.0069 * math.sin(rad(2 * lam))
        sind = math.sin(rad(lam)) * math.sin(rad(23.4397))
        cosd = math.cos(math.asin(sind))
        cosw = (math.sin(rad(elev)) - math.sin(rad(lat)) * sind) / (math.cos(rad(lat)) * cosd)
        if cosw < -1 or cosw > 1:
            return None, None
        w = math.degrees(math.acos(cosw))
        rise = (jtransit - w / 360.0 - 2440587.5) * 86400
        sett = (jtransit + w / 360.0 - 2440587.5) * 86400
        return rise, sett
    except Exception:
        return None, None

def getTwilight():
    try:
        lat, lon = getCoordsFromEntry(lockaaleStad)
    except Exception:
        lat, lon = None, None
    if lat is None or lon is None:
        return None
    dawn, dusk = _sunTimesUTC(lat, lon, time.time(), -6.0)
    if dawn is None:
        return None
    return strftime("%H:%M", localtime(dawn)), strftime("%H:%M", localtime(dusk))

def getMoonInfo(ts=None):
    if ts is None:
        ts = time.time()
    age = ((ts - MOON_NEW_REF) / 86400.0) % MOON_SYNODIC
    illum = int(round((1 - math.cos(2 * math.pi * age / MOON_SYNODIC)) / 2 * 100))
    names = [_("New moon"), _("Waxing crescent"), _("First quarter"), _("Waxing gibbous"),
             _("Full moon"), _("Waning gibbous"), _("Last quarter"), _("Waning crescent")]
    index = int(age / MOON_SYNODIC * 8 + 0.5) % 8
    phase = names[index]
    nextNew = ts + (MOON_SYNODIC - age) * 86400
    nextFull = ts + ((MOON_SYNODIC / 2 - age) % MOON_SYNODIC) * 86400
    return {"phase": phase, "illum": illum, "age": age, "nextNew": nextNew, "nextFull": nextFull, "index": index}

def _shortDate(ts):
    try:
        if config.plugins.TheWeather.dateformat.value == "dot":
            return strftime("%a %d.%m", localtime(ts))
    except Exception:
        pass
    return strftime("%a %d/%m", localtime(ts))

class SunMoonScreen(Screen):
    def __init__(self, session):
        Screen.__init__(self, session)
        if sz_w > 1800:
            skin = """
            <screen name="SunMoonScreen" position="center,center" size="1200,710" title="TheWeather - Sun and Moon">
            <widget name="suntitle" position="40,25" size="1120,60" font="Regular;46" foregroundColor="#00ffd700" backgroundColor="#00202020" transparent="1"/>
            <widget name="suntext" position="70,95" size="1090,270" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
            <widget name="moontitle" position="40,385" size="1120,60" font="Regular;46" foregroundColor="#00c0c0ff" backgroundColor="#00202020" transparent="1"/>
            <widget name="moontext" position="70,455" size="640,230" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
            <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/moon/moonbg.png" position="720,388" size="400,227" zPosition="1" alphatest="blend" scale="1"/>
            <widget name="moonicon" position="840,421" size="160,160" zPosition="2" alphatest="blend" scale="1"/>            
            </screen>"""
        else:
            skin = """
            <screen name="SunMoonScreen" position="center,center" size="800,473" title="TheWeather - Sun and Moon">
            <widget name="suntitle" position="27,17" size="746,40" font="Regular;30" foregroundColor="#00ffd700" backgroundColor="#00202020" transparent="1"/>
            <widget name="suntext" position="47,63" size="726,180" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
            <widget name="moontitle" position="27,256" size="746,40" font="Regular;30" foregroundColor="#00c0c0ff" backgroundColor="#00202020" transparent="1"/>
            <widget name="moontext" position="47,303" size="426,153" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
            <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/moon/moonbg.png" position="480,260" size="267,151" zPosition="1" alphatest="blend" scale="1"/>
            <widget name="moonicon" position="560,282" size="107,107" zPosition="2" alphatest="blend" scale="1"/>            
            </screen>"""
        self.skin = scaleSkin(skin)

        title = _("Sun times")
        try:
            if citynamedisplay:
                title += " - " + toStr(citynamedisplay)
        except Exception:
            pass
        self["suntitle"] = Label(title)
        sun = getSunInfo()
        if sun:
            lines = [_("Sunrise: ") + sun["rise"] + "   " + _("Sunset: ") + sun["set"],
                     _("Solar noon: ") + sun["noon"],
                     ] + ([_("Twilight: ") + "%s - %s" % getTwilight()] if getTwilight() else []) + [                     
                     _("Day length: ") + "%d h %02d min" % divmod(sun["len"], 60)]
            if sun["delta"] is not None:
                lines[-1] += "   (" + _("tomorrow") + " %+d min)" % sun["delta"]
            if sun["sunshine"] is not None:
                lines.append(_("Sunshine (rest of today): ") + "%d%%" % sun["sunshine"])
            solstice = getSolsticeText()
            if solstice:
                lines.append(solstice)
            self["suntext"] = Label("\n".join(lines))
        else:
            self["suntext"] = Label(_("No sun data available"))

        moon = getMoonInfo()
        self.moonIndex = moon["index"]
        self["moonicon"] = Pixmap()
        self.onLayoutFinish.append(self._showMoonIcon)        
        self["moontitle"] = Label(_("Moon phase"))
        self["moontext"] = Label("\n".join([
            _("Phase: ") + "%s (%d%%)" % (moon["phase"], moon["illum"]),
            _("Age: ") + "%.1f " % moon["age"] + _("days"),
            _("Next full moon: ") + _shortDate(moon["nextFull"]),
            _("Next new moon: ") + _shortDate(moon["nextNew"])]))
        self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {"ok": self.close, "cancel": self.close, "red": self.close}, -1)

    def _showMoonIcon(self):
        try:
            path = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/%s/moon/moon%d.png" % (SHARED_PACK, self.moonIndex)
            pix = safeLoadPNG(path)
            if pix:
                self["moonicon"].instance.setPixmap(pix)
        except Exception as e:
            print("[TheWeather] moon icon error:", e)

class TheWeatherSetup(ConfigListScreen, Screen):
    def __init__(self, session):
        Screen.__init__(self, session)
        if sz_w > 1800:
            skin = """
            <screen name="TheWeatherSetup" position="center,center" size="1200,580" title="TheWeather - Settings">
            <widget name="config" position="30,30" size="1140,450" itemHeight="50" scrollbarMode="showOnDemand"/>
            <widget name="key_red" position="30,505" size="400,50" font="Regular;34" halign="left" foregroundColor="#00ff4040" backgroundColor="#00202020" transparent="1"/>
            <widget name="key_green" position="450,505" size="400,50" font="Regular;34" halign="left" foregroundColor="#0040ff40" backgroundColor="#00202020" transparent="1"/>
            </screen>"""
        else:
            skin = """
            <screen name="TheWeatherSetup" position="center,center" size="800,393" title="TheWeather - Settings">
            <widget name="config" position="20,20" size="760,306" itemHeight="34" scrollbarMode="showOnDemand"/>
            <widget name="key_red" position="20,343" size="266,33" font="Regular;22" halign="left" foregroundColor="#00ff4040" backgroundColor="#00202020" transparent="1"/>
            <widget name="key_green" position="300,343" size="266,33" font="Regular;22" halign="left" foregroundColor="#0040ff40" backgroundColor="#00202020" transparent="1"/>
            </screen>"""
        self.skin = scaleSkin(skin)
        self.overlayCfg = ConfigSelection(default=str(_overlayMode), choices=[("0", _("OFF")), ("1", _("TEMP")), ("2", _("TEMP+RAIN"))])
        self.holidayCfg = ConfigYesNo(default=holidayBackgroundsEnabled)
        maCountry = config.plugins.TheWeather.maCountry.value
        regionChoices = self._maRegionChoices(maCountry)
        maRegion = config.plugins.TheWeather.maRegion.value
        if maRegion not in [c[0] for c in regionChoices]:
            maRegion = "all"
        self.maRegionCfg = ConfigSelection(default=maRegion, choices=regionChoices)
        self.maCountryEntry = getConfigListEntry(_("Official warnings (MeteoAlarm): country"), config.plugins.TheWeather.maCountry)
        self.maRegionEntry = getConfigListEntry(_("Official warnings: region"), self.maRegionCfg)
        self._maOldCountry = maCountry
        self._maPolls = 0
        self.maSetupTimer = eTimer()
        self._maSetupTimer_conn = safeTimerCallback(self.maSetupTimer, self._maSetupPoll)
        self.onClose.append(self.maSetupTimer.stop)
        lst = [
            getConfigListEntry(_("Temperature overlay on live TV"), self.overlayCfg),
            getConfigListEntry(_("Holiday backgrounds"), self.holidayCfg),            
            self.maCountryEntry,
            self.maRegionEntry,            
            getConfigListEntry(_("Auto-cycle days in main screen after"), config.plugins.TheWeather.autoCycle),
            getConfigListEntry(_("Show C after the degree sign"), config.plugins.TheWeather.unitC),
            getConfigListEntry(_("Wind speed unit"), config.plugins.TheWeather.windunit),
            getConfigListEntry(_("Show Beaufort scale"), config.plugins.TheWeather.beaufort),
            getConfigListEntry(_("Date format"), config.plugins.TheWeather.dateformat),
            getConfigListEntry(_("Auto refresh main screen after"), config.plugins.TheWeather.refreshInterval),
            getConfigListEntry(_("Show in main menu"), config.plugins.TheWeather.mainmenu),
        ]
        ConfigListScreen.__init__(self, lst, session=session)
        self["key_red"] = Label(_("Cancel"))
        self["key_green"] = Label(_("Save"))
        self["setupActions"] = ActionMap(["SetupActions", "ColorActions"], {"save": self.keySave, "ok": self.keySave, "green": self.keySave, "cancel": self.keyCancel, "red": self.keyCancel}, -2)

    # ---- MeteoAlarm region list (rebuilt when the country changes) ----
    def _maRegionChoices(self, country):
        choices = [("all", _("Whole country"))]
        regions = meteoalarmRegions(country) if country != "off" else {}
        for label, names in MA_PRESET_REGIONS.get(country, []):
            norms = [_maNorm(n) for n in names.split("|")]
            for gid in list(regions.keys()):
                if _maNorm(regions[gid]) in norms:
                    del regions[gid]
            regions["name:" + names] = label
        for gid, name in sorted(regions.items(), key=lambda x: _maNorm(x[1])):
            choices.append((gid, name))
        return choices

    def _maUpdateRegions(self):
        country = config.plugins.TheWeather.maCountry.value
        cur = self.maRegionCfg.value
        choices = self._maRegionChoices(country)
        keys = [c[0] for c in choices]
        self.maRegionCfg.setChoices(choices, default="all")
        self.maRegionCfg.value = cur if cur in keys else "all"
        self["config"].invalidate(self.maRegionEntry)

    def _maCountryMoved(self):
        if self["config"].getCurrent() is self.maCountryEntry:
            self.maRegionCfg.value = "all"
            self._maUpdateRegions()
            meteoalarmRefresh(config.plugins.TheWeather.maCountry.value)
            self._maPolls = 0
            self.maSetupTimer.start(1000, False)

    def _maSetupPoll(self):
        self._maPolls += 1
        if not _maBusy.get(config.plugins.TheWeather.maCountry.value) or self._maPolls >= 20:
            self.maSetupTimer.stop()
            self._maUpdateRegions()

    def keyLeft(self):
        ConfigListScreen.keyLeft(self)
        self._maCountryMoved()

    def keyRight(self):
        ConfigListScreen.keyRight(self)
        self._maCountryMoved()

    def keySave(self):
        global _overlayMode, holidayBackgroundsEnabled
        for x in self["config"].list:
            x[1].save()
        configfile.save()
        _overlayMode = int(self.overlayCfg.value)
        try:
            with open(OVERLAY_CFG, "w") as f:
                f.write(str(_overlayMode))
        except Exception as e:
            print("[TheWeather] overlay save error:", e)
        holidayBackgroundsEnabled = self.holidayCfg.value
        config.plugins.TheWeather.maRegion.value = self.maRegionCfg.value
        config.plugins.TheWeather.maRegion.save()
        configfile.save()
        if config.plugins.TheWeather.maCountry.value != self._maOldCountry:
            meteoalarmRefresh(force=True)        
        try:
            with open(CFG_DIR + "/TheWeather_holidays.cfg", "w") as f:
                f.write("1" if holidayBackgroundsEnabled else "0")
        except Exception as e:
            print("[TheWeather] holidays save error:", e)
        try:
            _overlayCheckVisibility()
        except Exception:
            pass
        self.close(True)

    def keyCancel(self):
        for x in self["config"].list:
            x[1].cancel()
        self.close(False)

class infoscreen(Screen):
    def __init__(self, session):
        global _overlayScreen, _overlayMode
        if sz_w > 1800:
            skin = """
                    <screen name="startScreen" flags="wfNoBorder" position="center,center" size="1920,1080">
                    <widget name="infos" position="85,45" size="1085,55" valign="center" halign="left" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,112" size="1920,3" zPosition="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,1010" size="1920,3" zPosition="1"/>
                    <widget source="session.VideoPicture" render="Pig" position="30,160" size="720,405" backgroundColor="#ff000000" zPosition="1"/>
                    <widget source="session.CurrentService" render="Label" position="30,125" size="720,36" zPosition="1" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" font="Regular;28" noWrap="1" valign="center" halign="center"><convert type="ServiceName">Name</convert></widget>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red34.png" position="192,1022" size="34,34" alphatest="blend"/>
                    <widget name="key_red" position="242,1015" size="370,100" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/green34.png" position="628,1022" size="34,34" alphatest="blend"/>
                    <widget name="key_green" position="678,1015" size="370,100" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow34.png" position="1064,1022" size="34,34" alphatest="blend"/>
                    <widget name="key_yellow" position="1114,1015" size="370,100" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/blue34.png" position="1500,1022" size="34,34" alphatest="blend"/>
                    <widget name="key_blue" position="1550,1015" size="370,100" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="helpinfo" position="900,186" size="800,600" valign="top" halign="left" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="version" position="1290,945" size="600,42" valign="center" halign="right" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    </screen>"""
        else:
            skin = """
                    <screen name="startScreen" flags="wfNoBorder" position="center,center" size="1280,720">
                    <widget name="infos" position="57,30" size="723,37" valign="center" halign="left" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,88" size="1280,2" zPosition="1"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,630" size="1280,2" zPosition="1"/>
                    <widget source="session.VideoPicture" render="Pig" position="85,120" size="417,243" backgroundColor="#ff000000" zPosition="1"/>
                    <widget source="session.CurrentService" render="Label" position="85,93" size="417,32" zPosition="1" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" font="Regular;28" noWrap="1" valign="center" halign="center"><convert type="ServiceName">Name</convert></widget>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red26.png" position="145,663" size="26,26" alphatest="blend"/>
                    <widget name="key_red" position="185,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/green26.png" position="420,663" size="26,26" alphatest="blend"/>
                    <widget name="key_green" position="460,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow26.png" position="695,663" size="26,26" alphatest="blend"/>
                    <widget name="key_yellow" position="735,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/blue26.png" position="970,663" size="26,26" alphatest="blend"/>
                    <widget name="key_blue" position="1010,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="helpinfo" position="700,106" size="400,320" valign="top" halign="left" zPosition="1" font="Regular;20" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    <widget name="version" position="860,590" size="400,28" valign="center" halign="right" zPosition="1" font="Regular;20" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                    </screen>"""

        self.session = session
        Screen.__init__(self, session)
        self.skin = scaleSkin(skin)
        self["infos"] = Label(_("Infoscreen"))
        self["key_red"] = Label(_("Exit"))
        self["key_green"] = Label(_("Standard Icons"))
        self["key_yellow"] = Label(_("Extra Icons "))
        self["key_blue"] = Label(_("Background"))
        self["helpinfo"] = Label(self._helpText())
        self["actions"] = ActionMap(["WizardActions", "MenuActions"], {"back": self.exit, "ok": self.toggleOverlay, "menu": self.openSetup}, -2)
        self["ColorActions"] = HelpableActionMap(self, "ColorActions", {"red": self.exit, "green": self.default, "yellow": self.extra, "blue": self.openBackgroundPicker}, -2)
        self["version"] = Label("TheWeather_v.%s" % version)

        AddNewScreen(self)
        self.onClose.append(lambda: RemoveScreen(self))

        self._closed = False
        self._updateCheckThread = None
        self._updateCheckResult = None
        self._updateCheckTimer = eTimer()
        self._updateCheckTimerConn = safeTimerCallback(self._updateCheckTimer, self._pollUpdateCheck)
        if _shouldCheckForUpdate():
            self._updateCheckThread = threading.Thread(target=self._updateCheckWorker)
            self._updateCheckThread.daemon = True
            self._updateCheckThread.start()
            self._updateCheckTimer.start(300, False)

        global _overlayInfoscreenOpen
        _overlayInfoscreenOpen = True
        _overlayCheckVisibility()

    def _updateCheckWorker(self):
        try:
            req = urllib2.Request(VERSION_URL, headers={'User-Agent': 'Mozilla/5.0'})
            remote = urlopen(req, timeout=15).read()
            self._updateCheckResult = remote.decode("utf-8").strip() if PY3 else remote.strip()
        except Exception as e:
            self._updateCheckResult = None
            print("[TheWeather] background update check failed:", e)
    
    def _pollUpdateCheck(self):
        if self._updateCheckThread is not None and self._updateCheckThread.is_alive():
            return
        self._updateCheckTimer.stop()
        _markUpdateChecked()
        if self._closed:
            return
        remoteVersion = self._updateCheckResult
        if remoteVersion and _versionTuple(remoteVersion) > _versionTuple(version):
            self.session.openWithCallback(
                lambda ret: doPluginUpdate(self.session) if ret else None,
                MessageBox,
                _("Update available: %s (current: %s)\nDownload and install now?") % (remoteVersion, version),
                MessageBox.TYPE_YESNO
            )
    
    def exit(self):
        if not _debounced():
            return
        global _overlayInfoscreenOpen
        _overlayInfoscreenOpen = False
        self._closed = True
        RemoveScreen(self)
        try:
            _overlayCheckVisibility()
        except Exception as e:
            print("[TheWeather] overlay update error on exit:", e)
        self.close()

    def _helpText(self):
        return _("Tip!\nPress OK here to cycle the overlay: %s\n\nPress MENU for extra settings.\n\nPress INFO in the main menu for sun and moon.") % (_("OFF") if _overlayMode == 0 else (_("TEMP") if _overlayMode == 1 else _("TEMP+RAIN")),) + "\n\nOfficial warnings: MeteoAlarm / EUMETNET"    
    
    def toggleOverlay(self):
        global _overlayMode
        _overlayMode = (_overlayMode + 1) % 3
        try:
            with open(OVERLAY_CFG, "w") as f:
                f.write(str(_overlayMode))
        except Exception as e:
            print("[TheWeather] toggleOverlay: config write error:", e)
        _overlayCheckVisibility()
        self["helpinfo"].setText(self._helpText())

    def openSetup(self):
        self.session.openWithCallback(self._setupClosed, TheWeatherSetup)

    def _setupClosed(self, *args):
        self["helpinfo"].setText(self._helpText())

    def default(self):
        self["helpinfo"].setText(_("Loading standard icons, please wait..."))
        with open(CFG_DIR + "/iconpack.cfg", "w") as f:
            f.write("Images")
        self.switchIconpackAndRestart("Images")

    def extra(self):
        self["helpinfo"].setText(_("Loading extra icons, please wait..."))
        with open(CFG_DIR + "/iconpack.cfg", "w") as f:
            f.write("Images_extra")
        self.switchIconpackAndRestart("Images_extra")

    def openBackgroundPicker(self):
        self.session.openWithCallback(self.backgroundPickerCallback, BackgroundPickerScreen)

    def backgroundPickerCallback(self, changed=None):
        pass

    def switchIconpackAndRestart(self, nieuwPad):
        global icoonpath, _restartTimer, _restartTimerConn, _restartInProgress
        if _restartInProgress:
            return
        _restartInProgress = True
        icoonpath = nieuwPad
        self.session.open(MessageBox, _("Icon pack changed.\nThe plugin will restart..."), MessageBox.TYPE_INFO, timeout=3)
        _restartTimer = eTimer()
        _restartTimerConn = safeTimerCallback(_restartTimer, self._finishIconpackRestart)
        _restartTimer.start(1500, True)

    def _finishIconpackRestart(self, ret=None):
        global _restartTimer, _restartTimerConn
        sess = self.session
        self.close()
        ClosePlugin()
        _restartTimer = eTimer()
        _restartTimerConn = safeTimerCallback(_restartTimer, lambda: _doIconpackRestart(sess))
        _restartTimer.start(50, True)


class CityPickerScreen(Screen):
    """2e location"""

    def __init__(self, session, steden):
        Screen.__init__(self, session)
        AddNewScreen(self)
        self.onClose.append(lambda: RemoveScreen(self))

        if sz_w > 1800:
            skin = """
                <screen name="CityPickerScreen" flags="wfNoBorder" position="center,center" size="1920,1080">
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,112" size="1920,3" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,1010" size="1920,3" zPosition="1"/>
                <widget source="global.CurrentTime" render="Label" position="1634,35" size="225,45" transparent="1" zPosition="3" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                <widget source="global.CurrentTime" render="Label" position="1409,74" size="450,37" transparent="1" zPosition="3" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                <widget source="session.VideoPicture" render="Pig" position="30,160" size="720,405" backgroundColor="#ff000000" zPosition="1"/>
                <widget source="session.CurrentService" render="Label" position="30,125" size="720,36" zPosition="1" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" font="Regular;28" noWrap="1" valign="center" halign="center"><convert type="ServiceName">Name</convert></widget>
                <widget name="list" position="840,160" size="975,630" scrollbarMode="showOnDemand" selectionPixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/list/list97563.png"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red34.png" position="192,1022" size="34,34" alphatest="blend"/>
                <widget name="key_red" position="242,1015" size="370,48" zPosition="1" font="Regular;40" halign="left" transparent="1" foregroundColor="#00ffffff" backgroundColor="#00202020" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="2elocation" position="840,50" size="900,55" valign="center" halign="left" zPosition="1" font="Regular;44" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                </screen>"""
        else:
            skin = """
                <screen name="CityPickerScreen" flags="wfNoBorder" position="center,center" size="1280,720">
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,88" size="1280,2" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,630" size="1280,2" zPosition="1"/>
                <widget source="global.CurrentTime" render="Label" position="1091,12" size="150,55" transparent="1" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="left"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                <widget source="global.CurrentTime" render="Label" position="941,32" size="300,55" transparent="1" zPosition="1" font="Regular;16" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="left"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                <widget source="session.VideoPicture" render="Pig" position="85,120" size="417,243" backgroundColor="#ff000000" zPosition="1"/>
                <widget source="session.CurrentService" render="Label" position="85,93" size="417,32" zPosition="1" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" font="Regular;28" noWrap="1" valign="center" halign="center"><convert type="ServiceName">Name</convert></widget>
                <widget name="list" position="630,100" size="650,462" scrollbarMode="showOnDemand" selectionPixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/list/list65043.png"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red26.png" position="145,663" size="26,26" alphatest="blend"/>
                <widget name="key_red" position="185,663" size="220,32" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="2elocation" position="630,30" size="620,50" valign="center" halign="left" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                </screen>"""

        self.skin = scaleSkin(skin)
        self._steden = steden
        self.res = []

        for stad in steden:
            cleanmadecity = stripCoords(stad).rsplit("-", 1)[0]
            if sz_w > 1800:
                self.res.append([stad, MultiContentEntryText(pos=(0, 0), size=(960, 63), font=0, flags=RT_HALIGN_LEFT, text=cleanmadecity, color_sel=0x00D2D226)])
            else:
                self.res.append([stad, MultiContentEntryText(pos=(0, 0), size=(580, 42), font=0, flags=RT_HALIGN_LEFT, text=cleanmadecity, color_sel=0x00D2D226)])

        self["list"] = MenuList(self.res, True, eListboxPythonMultiContent)
        if sz_w > 1800:
            self["list"].l.setItemHeight(63)
            self["list"].l.setFont(0, gFont("Regular", 50))
        else:
            self["list"].l.setItemHeight(42)
            self["list"].l.setFont(0, gFont("Regular", 33))
        self["list"].show()
        self["2elocation"] = Label(_("Choose 2nd location:"))
        self["key_red"] = Label(_("Exit"))
        self["actions"] = ActionMap(["WizardActions", "MenuActions"], {
            "ok": self.selecteer,
            "back": self.annuleer,
            "cancel": self.annuleer,
        }, -1)
        self["ColorActions"] = HelpableActionMap(self, "ColorActions", {
            "red": self.annuleer,
        }, -1)

    def selecteer(self):
        idx = self["list"].getSelectedIndex()
        if 0 <= idx < len(self._steden):
            self.close(self._steden[idx])
        else:
            self.close(None)

    def annuleer(self):
        self.close(None)

class twolocations(Screen):
    COMPARE_CFG = CFG_DIR + "/TheWeather_compare.cfg"
    def __init__(self, session):
        Screen.__init__(self, session)
        AddNewScreen(self)
        self.onClose.append(lambda: RemoveScreen(self))
        self.compareCity = ""
        if os.path.exists(self.COMPARE_CFG):
            try:
                with open(self.COMPARE_CFG) as f:
                    val = f.read().strip()
                    if val:
                        self.compareCity = val
            except Exception:
                pass
        if sz_w > 1800:
            skin = """
                <screen name="twolocations" flags="wfNoBorder" position="center,center" size="1920,1080">
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,112" size="1920,3" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,1010" size="1920,3" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="958,112" size="3,868" zPosition="1"/>
                <widget source="global.CurrentTime" render="Label" position="1634,35" size="225,45" transparent="1" zPosition="3" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                <widget source="global.CurrentTime" render="Label" position="1409,74" size="450,37" transparent="1" zPosition="3" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                <widget name="loc1name"     position="40,125"   size="880,72"  zPosition="3" font="Regular;58" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="center" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1icon"     position="140,215"  size="160,160" zPosition="3" alphatest="blend"/>
                <widget name="loc1maxtemp"  position="320,215"  size="380,95"  zPosition="3" font="Regular;78" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1mintemp"  position="320,310"  size="380,60"  zPosition="3" font="Regular;48" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1weertype" position="320,400"  size="600,100"  zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="top" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1feel"     position="320,512"  size="600,52"  zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1wind"     position="320,574"  size="600,52"  zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1rain"     position="320,636"  size="600,52"  zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1sun"      position="320,698"  size="600,52"  zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1alert"    position="320,764"  size="808,68"  zPosition="3" font="Regular;48" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1alerticon" position="216,724"  size="64,64"   zPosition="4" alphatest="blend" transparent="1"/>
                <widget name="loc2name"     position="1000,125" size="880,72"  zPosition="3" font="Regular;58" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="center" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2icon"     position="1100,215" size="160,160" zPosition="3" alphatest="blend"/>
                <widget name="loc2maxtemp"  position="1280,215" size="380,95"  zPosition="3" font="Regular;78" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2mintemp"  position="1280,310" size="380,60"  zPosition="3" font="Regular;48" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2weertype" position="1280,400" size="600,100"  zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="top" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2feel"     position="1280,512" size="600,52"  zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2wind"     position="1280,574" size="600,52"  zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2rain"     position="1280,636" size="600,52"  zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2sun"      position="1280,698" size="600,52"  zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2alert"    position="1280,764" size="808,68"  zPosition="3" font="Regular;48" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2alerticon" position="1176,724" size="64,64"  zPosition="4" alphatest="blend" transparent="1"/>
                <widget name="statusmsg"    position="40,808"   size="1840,56" zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="center" valign="center" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red34.png"    position="192,1022"  size="34,34" alphatest="blend"/>
                <widget name="key_red" position="242,1015"  size="370,48" zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow34.png" position="628,1022"  size="34,34" alphatest="blend"/>
                <widget name="comp" position="85,45" size="1085,55" valign="center" halign="left" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="key_yellow" position="678,1015"  size="600,48" zPosition="3" font="Regular;40" foregroundColor="#00ffffff" backgroundColor="#00202020" halign="left" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                </screen>"""
        else:
            skin = """
                <screen name="twolocations" flags="wfNoBorder" position="center,center" size="1280,720">
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,88"   size="1280,2" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,630" size="1280,2" zPosition="1"/>
                <widget source="global.CurrentTime" render="Label" position="1090,18" size="170,40" transparent="1" zPosition="3" font="Regular;30" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                <widget source="global.CurrentTime" render="Label" position="940,52"  size="320,34" transparent="1" zPosition="3" font="Regular;20" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                <widget name="loc1name"     position="244,95"    size="618,52"  zPosition="3" font="Regular;42" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1icon"     position="94,143"   size="130,130" scale="1" zPosition="3" alphatest="blend"/>
                <widget name="loc1maxtemp"  position="244,158"  size="470,80"  zPosition="3" font="Regular;72" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1mintemp"  position="244,238"  size="470,44"  zPosition="3" font="Regular;36" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1weertype" position="244,296"  size="474,78"  zPosition="3" font="Regular;30" halign="left" valign="top" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1feel"     position="244,382"  size="474,40"  zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1wind"     position="244,428"  size="474,40"  zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1rain"     position="244,474"  size="474,40"  zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1sun"      position="244,520"  size="474,40"  zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1alert"    position="244,572"  size="576,50"  zPosition="3" font="Regular;36" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc1alerticon" position="183,542"  size="42,42"   zPosition="4" alphatest="blend" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="loc2name"     position="842,95"   size="618,52"  zPosition="3" font="Regular;42" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2icon"     position="692,143"  size="130,130" scale="1" zPosition="3" alphatest="blend"/>
                <widget name="loc2maxtemp"  position="842,158"  size="470,80"  zPosition="3" font="Regular;72" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2mintemp"  position="842,238"  size="470,44"  zPosition="3" font="Regular;36" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2weertype" position="842,296"  size="474,78"  zPosition="3" font="Regular;30" halign="left" valign="top" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2feel"     position="842,382"  size="474,40"  zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2wind"     position="842,428"  size="474,40"  zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2rain"     position="842,474"  size="474,40"  zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2sun"      position="842,520"  size="474,40"  zPosition="3" font="Regular;32" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2alert"    position="842,572"  size="576,50"  zPosition="3" font="Regular;36" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="loc2alerticon" position="781,542" size="42,42"   zPosition="4" alphatest="blend" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <widget name="statusmsg"    position="10,602"   size="1260,44" zPosition="3" font="Regular;30" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red26.png" position="145,663" size="26,26" alphatest="blend"/>
                <widget name="key_red" position="185,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="comp" position="57,30" size="723,37" valign="center" halign="left" zPosition="1" font="Regular;24"  foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow26.png" position="695,663" size="26,26" alphatest="blend"/>
                <widget name="key_yellow" position="735,663" size="220,32" zPosition="1" font="Regular;24" halign="left"  foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                </screen>"""

        self.skin = scaleSkin(skin)

        for n in ["loc1name","loc1maxtemp","loc1mintemp","loc1weertype","loc1feel","loc1wind","loc1rain","loc1sun","loc1alert",
                  "loc2name","loc2maxtemp","loc2mintemp","loc2weertype","loc2feel","loc2wind","loc2rain","loc2sun","loc2alert",
                  "statusmsg","key_red","key_yellow"]:
            self[n] = Label("")
        for n in ["loc1icon", "loc2icon", "loc1alerticon", "loc2alerticon"]:
            self[n] = Pixmap()

        self["actions"] = ActionMap(["WizardActions","MenuActions"], {"back": self.exit, "cancel": self.exit}, -1)
        self["ColorActions"] = HelpableActionMap(self, "ColorActions", {"red": self.exit, "yellow": self.changeCompareCity, "blue": self.exit}, -1)
        self["key_red"] = Label(_("Exit"))
        self["key_yellow"] = Label(_("Choose 2nd location"))
        self["comp"] = Label(_("Compare Locations"))

        self.fillLoc1()
        if self.compareCity:
            self.fillLoc2(self.compareCity)
        else:
            self._setText("loc2name", _("No 2nd location"))
            self._setText("statusmsg", _("Press YELLOW to choose a 2nd location."))

        self.iconFixTimer = eTimer()
        self._iconFixTimer_conn = safeTimerCallback(self.iconFixTimer, self.reloadIcons)
        self.iconFixTimer.start(300, True)

        self.rotating = True
        self._rotIdx = -1
        self._rotBusy = False
        self._rotResult = None
        self._rotCity = None
        self._rotTimer = eTimer()
        self._rotTimerConn = safeTimerCallback(self._rotTimer, self._rotateNext)
        self._rotPollTimer = eTimer()
        self._rotPollConn = safeTimerCallback(self._rotPollTimer, self._rotPoll)
        self.onClose.append(self._stopRotate)
        self._rotTimer.start(COMPARE_ROTATE_SECONDS * 1000, False)

    def _setText(self, key, value):
        
        try:
            self[key].setText("" if value is None else str(value))
        except Exception as e:
            print("twolocations _setText error on", key, ":", e)

    def _fillLocation(self, data, naam, prefix):
        
        try:
            dag = data["days"][0]
        except Exception:
            self._setText(prefix + "name", _("Data error"))
            return

        self._setText(prefix + "name", naam)

        try:
            curtemp = "%.1f" % dag["hours"][0]["temperature"] + DEG + "C"
        except Exception:
            try:
                curtemp = "%.0f" % dag["maxtemperature"] + DEG + "C"
            except Exception:
                curtemp = "--"
        self._setText(prefix + "maxtemp", curtemp)

        try:
            mintemp = "%.0f" % dag["mintemperature"] + DEG + "C / " + "%.0f" % dag["maxtemperature"] + DEG + "C"
        except Exception:
            mintemp = "--"
        self._setText(prefix + "mintemp", mintemp)

        try:
            weertypeIcon = dag["hours"][0]["iconcode"]
        except Exception:
            weertypeIcon = dag.get("iconcode", "")
        try:
            self._setText(prefix + "weertype", icontotext(weertypeIcon))
        except Exception:
            pass

        try:
            hours = dag.get("hours", [])
            if hours and "feeltemperature" in hours[0]:
                feeltemp = hours[0]["feeltemperature"]
            else:
                feeltemp = dag.get("feeltemperature", dag.get("maxtemperature", "--"))
            
            self._setText(prefix + "feel", _("Feels Like: ") + "%.1f" % float(feeltemp) + DEG + "C")
        except Exception:
            pass

        try:
            ws = dag.get("windspeed", 0)
            self._setText(prefix + "wind", _("Wind: ") + windspeed_with_beaufort(ws))
        except Exception:
            pass

        try:
            rainmm = dag.get("precipitationmm", 0)
            self._setText(prefix + "rain", _("Rain: ") + "%.1f mm" % float(rainmm))
        except Exception:
            pass

        try:
            sunrise = (str(dag.get("sunrise", "")).split("T")[1])[:-3]
            sunset  = (str(dag.get("sunset",  "")).split("T")[1])[:-3]
            self._setText(prefix + "sun", _("Sun: ") + sunrise + "  -  " + sunset)
        except Exception:
            self._setText(prefix + "sun", "")

        try:
            alertkleur, alerttekst = localWeatherAlert(dag)
            if alerttekst:
                kleurwaarde = {"yellow": gRGB(0xf2c200), "orange": gRGB(0xff8c00),
                               "red": gRGB(0xe02020), "blue": gRGB(0x40a0ff)}.get(alertkleur, gRGB(0xffffff))
                self._setText(prefix + "alert", alerttekst)
                try:
                    if self[prefix + "alert"].instance is not None:
                        self[prefix + "alert"].instance.setForegroundColor(kleurwaarde)
                except Exception:
                    pass
                try:
                    if sz_w > 1800:
                        alerticon = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/alert/alert_" + alertkleur + ".png"
                    else:
                        alerticon = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/alert/alert_" + alertkleur + "_sd.png"
                    if self[prefix + "alerticon"].instance is not None:
                        self[prefix + "alerticon"].instance.setPixmapFromFile(alerticon)
                        self[prefix + "alerticon"].show()
                except Exception:
                    self[prefix + "alerticon"].hide()
            else:
                self._setText(prefix + "alert", "")
                self[prefix + "alerticon"].hide()
        except Exception:
            pass

        try:
            iconcode = dag["hours"][0]["iconcode"]
        except Exception:
            iconcode = dag.get("iconcode", "")
        
        if sz_w > 1800:
            iconbestand = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + icoonpath + "/iconbighd/" + str(iconcode) + ".png"
        else:
            iconbestand = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + icoonpath + "/iconbighd/" + str(iconcode) + ".png"
        try:
            if self[prefix + "icon"].instance is not None:
                self[prefix + "icon"].instance.setPixmapFromFile(iconbestand)
        except Exception:
            pass
            
    def reloadIcons(self):
        
        self.fillLoc1()
        if self.compareCity:
            self.fillLoc2(self.compareCity)

    def fillLoc1(self):
        global weatherData, citynamedisplay
        try:
            self._fillLocation(weatherData, citynamedisplay, "loc1")
        except Exception as e:
            print("twolocations fillLoc1 error:", e)
            self._setText("loc1name", _("Error loading"))

    def fillLoc2(self, city):
        self._setText("statusmsg", _("Loading..."))
        try:
            data, naam = getLocWeerFor(city)
            if data and naam:
                self._fillLocation(data, naam, "loc2")
                self._setText("statusmsg", "")
            else:
                self._setText("loc2name", _("Not found"))
                self._setText("statusmsg", _("City not found. Press YELLOW to change."))
        except Exception as e:
            print("twolocations fillLoc2 error:", e)
            self._setText("loc2name", _("Error loading"))
            self._setText("statusmsg", _("Error fetching data."))

    def _rotCities(self):
        cur = stripCoords(lockaaleStad or "")
        return [c.strip() for c in SavedLokaleWeer if c.strip() and stripCoords(c.strip()) != cur]

    def _rotateNext(self):
        if not self.rotating or self._rotBusy:
            return
        cities = self._rotCities()
        if not cities:
            return
        self._rotIdx = (self._rotIdx + 1) % len(cities)
        city = cities[self._rotIdx]
        if weatherCacheIsFresh(city):
            self._rotShow(city)
            return
        self._rotBusy = True
        self._rotResult = None
        self._rotCity = city
        t = threading.Thread(target=self._rotWorker, args=(city,))
        t.daemon = True
        t.start()
        self._rotPollTimer.start(300, False)

    def _rotWorker(self, city):
        try:
            prefetchWeather(city)
            self._rotResult = True
        except Exception as e:
            print("[TheWeather] twolocations rotatie mislukt:", e)
            self._rotResult = False

    def _rotPoll(self):
        if self._rotResult is None:
            return
        self._rotPollTimer.stop()
        ok = self._rotResult
        self._rotResult = None
        self._rotBusy = False
        if ok and self.rotating:
            self._rotShow(self._rotCity)

    def _rotShow(self, city):
        try:
            mydata = stripCoords(city)
            data = _weatherCacheGet(int(mydata.rsplit("-", 1)[1]))
            if data:
                self._fillLocation(data, str(mydata.rsplit("-", 1)[0]), "loc2")
                self._setText("statusmsg", "")
        except Exception as e:
            print("[TheWeather] twolocations _rotShow error:", e)

    def _stopRotate(self):
        self.rotating = False
        self._rotTimer.stop()
        self._rotPollTimer.stop()

    def changeCompareCity(self):
        global SavedLokaleWeer
        if not SavedLokaleWeer:
            self.session.open(MessageBox, _("No saved cities found.\nFirst add cities via the location screen."), MessageBox.TYPE_INFO)
            return
        self.session.openWithCallback(self.onCompareCityChosen, CityPickerScreen, SavedLokaleWeer)

    def onCompareCityChosen(self, stadcode=None):
        self.rotating = False
        if not stadcode:
            return
        self.compareCity = stadcode
        try:
            with open(self.COMPARE_CFG, "w") as f:
                f.write(self.compareCity)
        except Exception as e:
            print("twolocations: saving 2nd city failed:", e)
        self.fillLoc2(self.compareCity)

    def exit(self):
        self.close()


class BackgroundPickerScreen(Screen):
    BG_CFG = CFG_DIR + "/TheWeather_bg.cfg"
    BG_DIR = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/backgrounds/"
    EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp")

    def __init__(self, session):
        Screen.__init__(self, session)
        AddNewScreen(self)
        self.onClose.append(self._cleanupPreview)
        self.onClose.append(lambda: RemoveScreen(self))

        if sz_w > 1800:
            skin = """
                <screen name="BackgroundPickerScreen" flags="wfNoBorder" position="center,center" size="1920,1080">
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,112" size="1920,3" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,1010" size="1920,3" zPosition="1"/>
                <widget source="global.CurrentTime" render="Label" position="1634,35" size="225,45" transparent="1" zPosition="3" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                <widget source="global.CurrentTime" render="Label" position="1409,74" size="450,37" transparent="1" zPosition="3" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                <widget name="preview" position="30,160" size="720,405" zPosition="1" alphatest="blend"/>
                <widget name="list" position="840,160" size="975,756" scrollbarMode="showOnDemand" selectionPixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/list/list97563.png"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red34.png" position="192,1022" size="34,34" alphatest="blend"/>
                <widget name="key_red" position="242,1015" size="370,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/green34.png" position="628,1022" size="34,34" alphatest="blend"/>
                <widget name="key_green" position="678,1015" size="600,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow34.png" position="1200,1022" size="34,34" alphatest="blend"/>
                <widget name="key_yellow" position="1250,1015" size="600,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/blue34.png" position="1500,1022" size="34,34" alphatest="blend"/>
                <widget name="key_blue" position="1550,1015" size="370,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="backgr" position="85,45" size="1085,55" valign="center" halign="left" zPosition="1" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                </screen>"""
        else:
            skin = """
                <screen name="BackgroundPickerScreen" flags="wfNoBorder" position="center,center" size="1280,720">
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,88" size="1280,2" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,630" size="1280,2" zPosition="1"/>
                <widget source="global.CurrentTime" render="Label" position="1091,12" size="150,55" transparent="1" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                <widget source="global.CurrentTime" render="Label" position="941,32" size="300,55" transparent="1" zPosition="1" font="Regular;16" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%a %d/%m/%y</convert></widget>
                <widget name="preview" position="20,110" size="417,243" zPosition="1" alphatest="blend"/>
                <widget name="list" position="630,100" size="650,530" scrollbarMode="showOnDemand" selectionPixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/list/list65043.png"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red26.png" position="145,663" size="26,26" alphatest="blend"/>
                <widget name="key_red" position="185,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/green26.png" position="420,663" size="26,26" alphatest="blend"/>
                <widget name="key_green" position="460,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/blue26.png" position="970,663" size="26,26" alphatest="blend"/>
                <widget name="key_blue" position="1005,663" size="260,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow26.png" position="700,663" size="26,26" alphatest="blend"/>
                <widget name="key_yellow" position="735,663" size="280,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="backgr" position="57,30" size="723,37" valign="center" halign="left" zPosition="1" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                </screen>"""

        self.skin = scaleSkin(skin)

        self._bestanden = []
        if os.path.isdir(self.BG_DIR):
            for f in sorted(os.listdir(self.BG_DIR)):
                if f.lower().endswith(self.EXTENSIONS):
                    self._bestanden.append(os.path.join(self.BG_DIR, f))

        self._bestanden.insert(0, "")
        self._bestanden.insert(1, "__AUTO__")
        self._bestanden.insert(2, "__DOWNLOAD__")

        self.res = []
        for pad in self._bestanden:
            if pad == "":
                naam = _("Standard")
            elif pad == "__AUTO__":
                naam = _("Auto (weather-based)")
            elif pad == "__DOWNLOAD__":
                naam = _("Download extra backgrounds")
            else:
                naam = os.path.basename(pad)
            if sz_w > 1800:
                self.res.append([pad, MultiContentEntryText(pos=(0, 0), size=(860, 63), font=0, flags=RT_HALIGN_LEFT, text=naam, color_sel=0x00D2D226)])
            else:
                self.res.append([pad, MultiContentEntryText(pos=(0, 0), size=(580, 42), font=0, flags=RT_HALIGN_LEFT, text=naam, color_sel=0x00D2D226)])

        self["list"] = MenuList(self.res, True, eListboxPythonMultiContent)
        if sz_w > 1800:
            self["list"].l.setItemHeight(63)
            self["list"].l.setFont(0, gFont("Regular", 50))
        else:
            self["list"].l.setItemHeight(42)
            self["list"].l.setFont(0, gFont("Regular", 33))
        self["list"].show()

        self["backgr"] = Label(_("Choose background:"))
        self["key_red"] = Label(_("Exit"))
        self["key_green"] = Label(_("Select"))
        self["key_yellow"] = Label(_("Standard"))
        global holidayBackgroundsEnabled
        self["key_blue"] = Label(_("Holidays: On") if holidayBackgroundsEnabled else _("Holidays: Off"))
        self["preview"] = Pixmap()

        self["actions"] = ActionMap(["WizardActions", "MenuActions"], {
            "ok": self.selecteer,
            "back": self.annuleer,
            "cancel": self.annuleer,
            "up": self.omhoog,
            "down": self.omlaag,
        }, -1)
        self["ColorActions"] = HelpableActionMap(self, "ColorActions", {
            "red": self.annuleer,
            "green": self.selecteer,
            "yellow": self.resetStandaard,
            "blue": self.toggleHolidays,
        }, -1)

        self.picload = ePicLoad()
        self._preview_picload_conn = safeSignalConnect(self.picload.PictureData, self.previewLoaded)

        self.previewTimer = eTimer()
        self._previewTimer_conn = safeTimerCallback(self.previewTimer, self.laadPreview)
        self.previewTimer.start(400, True)

        global backgroundpath, backgroundAutoWeather
        if backgroundAutoWeather and "__AUTO__" in self._bestanden:
            idx = self._bestanden.index("__AUTO__")
            self["list"].moveToIndex(idx)
        elif backgroundpath in self._bestanden:
            idx = self._bestanden.index(backgroundpath)
            self["list"].moveToIndex(idx)

    def _cleanupPreview(self):
        if hasattr(self, "previewTimer") and self.previewTimer:
            try:
                self.previewTimer.stop()
            except Exception:
                pass
        if hasattr(self, "_preview_picload_conn") and self._preview_picload_conn:
            try:
                self._preview_picload_conn.disconnect()
            except Exception:
                pass
            self._preview_picload_conn = None
        if hasattr(self, "picload") and self.picload:
            try:
                self.picload.startDecode("")
            except Exception:
                pass
            self.picload = None
    
    def omhoog(self):
        self["list"].up()
        self.previewTimer.start(300, True)

    def omlaag(self):
        self["list"].down()
        self.previewTimer.start(300, True)

    def laadPreview(self):
        idx = self["list"].getSelectedIndex()
        pad = self._bestanden[idx] if idx < len(self._bestanden) else ""
        if pad == "__AUTO__":
            pad = getAutoWeatherBackground()
        elif pad == "__DOWNLOAD__":
            pad = ""
        if not pad:
            if sz_w > 1800:
                pad = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/backgroundhd.png"
            else:
                pad = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/backgroundhd.png"
        try:
            if sz_w > 1800:
                self.picload.setPara([S(720), S(405), 1, 1, False, 1, "#ff000000"])
            else:
                self.picload.setPara([417, 243, 1, 1, False, 1, "#ff000000"])
            self.picload.startDecode(pad)
        except Exception as e:
            print("BackgroundPicker laadPreview fout:", e)

    def previewLoaded(self, picInfo=None):
        try:
            ptr = self.picload.getData()
            if ptr is not None:
                self["preview"].instance.setPixmap(ptr)
                self["preview"].show()
        except Exception as e:
            print("BackgroundPicker previewLoaded error:", e)

    def _backToSevendays(self):
        for scr in list(screens):
            if scr is self:
                continue
            if isinstance(scr, sevendays):
                try:
                    scr.loadBackground()
                except Exception as e:
                    print("BackgroundPicker: kon achtergrond van sevendays niet verversen:", e)
            else:
                try:
                    scr.close()
                except Exception as e:
                    print("BackgroundPicker: kon tussenliggend scherm niet sluiten:", e)

    def _hasAutoBackgrounds(self):
        if not os.path.isdir(AUTO_BG_DIR):
            return False
        for f in os.listdir(AUTO_BG_DIR):
            if f.lower().endswith(AUTO_BG_EXTENSIONS):
                return True
        return False
    
    def selecteer(self):
        global backgroundpath, backgroundAutoWeather
        idx = self["list"].getSelectedIndex()
        pad = self._bestanden[idx] if idx < len(self._bestanden) else ""
        if pad == "__DOWNLOAD__":
            self.downloadAutoBackgrounds()
            return
        if pad == "__AUTO__":
            if not self._hasAutoBackgrounds():
                self.session.open(
                    MessageBox,
                    _("No automatic backgrounds found.\nPlease use 'Download extra backgrounds' first."),
                    MessageBox.TYPE_WARNING,
                    timeout=5
                )
                return
            backgroundAutoWeather = True
            backgroundpath = ""
            cfgval = "AUTO"
        else:
            backgroundAutoWeather = False
            backgroundpath = pad
            cfgval = pad
        try:
            with open(self.BG_CFG, "w") as f:
                f.write(cfgval)
        except Exception as e:
            print("BackgroundPicker: save failed:", e)
        self._backToSevendays()
        self.session.openWithCallback(self._afterSaveMessage, MessageBox, _("Loading background image, please wait..."), MessageBox.TYPE_INFO, timeout=4)

    def _afterSaveMessage(self, *args):
        self.close(True)

    def downloadAutoBackgrounds(self):
        self.session.open(MessageBox, _("Downloading backgrounds, please wait..."), MessageBox.TYPE_INFO, timeout=3)
        try:
            if not os.path.exists(AUTO_BG_DIR):
                os.makedirs(AUTO_BG_DIR)
            if not os.path.exists(self.BG_DIR):
                os.makedirs(self.BG_DIR)
            tmpZip = "/tmp/theweather_bgauto.zip"
            req = urllib2.Request(AUTO_BG_ZIP_URL, headers={'User-Agent': 'Mozilla/5.0'})
            handler = urllib2.urlopen(req, timeout=20)
            with open(tmpZip, "wb") as f:
                f.write(handler.read())
            with zipfile.ZipFile(tmpZip, "r") as z:
                for entry in z.namelist():
                    if entry.endswith("/"):
                        continue
                    naam = os.path.basename(entry)
                    if not naam:
                        continue
                    if entry.startswith("auto/"):
                        doel = os.path.join(AUTO_BG_DIR, naam)
                    elif entry.startswith("extra/"):
                        doel = os.path.join(self.BG_DIR, naam)
                    else:
                        continue
                    with z.open(entry) as bron, open(doel, "wb") as uit:
                        shutil.copyfileobj(bron, uit)
            os.remove(tmpZip)
            self.session.openWithCallback(self._afterSaveMessage, MessageBox, _("Backgrounds downloaded successfully."), MessageBox.TYPE_INFO, timeout=3)
        except Exception as e:
            print("[TheWeather] downloadAutoBackgrounds error:", e)
            self.session.open(MessageBox, _("Download failed:\n%s") % str(e), MessageBox.TYPE_ERROR, timeout=5)

    def resetStandaard(self):
        global backgroundpath, backgroundAutoWeather
        backgroundpath = ""
        backgroundAutoWeather = False
        try:
            with open(self.BG_CFG, "w") as f:
                f.write("")
        except Exception as e:
            print("BackgroundPicker: reset failed:", e)
        self._backToSevendays()
        self.session.openWithCallback(self._afterSaveMessage, MessageBox, _("Background reset to standard."), MessageBox.TYPE_INFO, timeout=2)

    def toggleHolidays(self):
        global holidayBackgroundsEnabled
        holidayBackgroundsEnabled = not holidayBackgroundsEnabled
        try:
            with open(CFG_DIR + "/TheWeather_holidays.cfg", "w") as f:
                f.write("1" if holidayBackgroundsEnabled else "0")
        except Exception as e:
            print("BackgroundPicker: holiday toggle save failed:", e)
        self["key_blue"].setText(_("Holidays: On") if holidayBackgroundsEnabled else _("Holidays: Off"))
        self.previewTimer.start(400, True)

    def annuleer(self):
        self.close(False)

def doPluginUpdate(session):
    session.open(MessageBox, _("Downloading update, please wait..."), MessageBox.TYPE_INFO, timeout=3)
    try:
        tmpZip = "/tmp/theweather_update.zip"
        req = urllib2.Request(PLUGIN_ZIP_URL, headers={'User-Agent': 'Mozilla/5.0'})
        handler = urlopen(req, timeout=30)
        with open(tmpZip, "wb") as f:
            f.write(handler.read())
        with zipfile.ZipFile(tmpZip, "r") as z:
            for entry in z.namelist():
                if entry.endswith("/"):
                    continue
                if entry.startswith(UPDATE_EXCLUDE_PREFIXES):
                    continue
                doel = os.path.join(PLUGIN_DIR, entry)
                doelDir = os.path.dirname(doel)
                if doelDir and not os.path.exists(doelDir):
                    os.makedirs(doelDir)
                with z.open(entry) as bron, open(doel, "wb") as uit:
                    shutil.copyfileobj(bron, uit)
        os.remove(tmpZip)
        session.openWithCallback(
            lambda ret: _scheduleRestart(session) if ret else session.open(MessageBox, _("The new version will be active after the next restart of Enigma2."), MessageBox.TYPE_INFO, timeout=5),
            MessageBox,
            _("Update installed.\nRestart Enigma2 now to load the new version?"),
            MessageBox.TYPE_YESNO
        )
    except Exception as e:
        print("[TheWeather] doPluginUpdate error:", e)
        session.open(MessageBox, _("Update failed:\n%s") % str(e), MessageBox.TYPE_ERROR, timeout=5)

def AddNewScreen(screen):
    screens.append(screen)

def RemoveScreen(screen):
    try:
        screens.remove(screen)
    except ValueError:
        pass

def ClosePlugin():
    for screen in list(screens):
        try:
            screen.close()
        except Exception as e:
            print("[TheWeather] ClosePlugin: sluiten van scherm mislukt:", e)
    del screens[:]

class _SignalConnection(object):
    def __init__(self, disconnect_func):
        self._disconnect_func = disconnect_func
    def disconnect(self):
        if self._disconnect_func:
            try:
                self._disconnect_func()
            except Exception:
                pass
            self._disconnect_func = None

def safeSignalConnect(sig, func):
    if hasattr(sig, "get"):
        try:
            sig.get().append(func)
            return _SignalConnection(lambda: sig.get().remove(func))
        except Exception as e:
            print("[TheWeather] safeSignalConnect: .get().append faalde:", e)

    if hasattr(sig, "connect"):
        try:
            conn = sig.connect(func)
            if conn is not None:
                if hasattr(conn, "disconnect"):
                    return _SignalConnection(conn.disconnect)
                else:
                    holder = {"conn": conn}
                    def _drop():
                        holder["conn"] = None
                    return _SignalConnection(_drop)
        except Exception as e:
            print("[TheWeather] safeSignalConnect: .connect faalde:", e)

    try:
        from enigma import eConnectCallback
        return eConnectCallback(sig, func)
    except Exception as e:
        print("[TheWeather] safeSignalConnect: eConnectCallback faalde:", e)

    try:
        sig.append(func)
        return _SignalConnection(lambda: sig.remove(func))
    except Exception as e:
        print("[TheWeather] safeSignalConnect: .append faalde:", e)

def latlon_to_tilef(lat, lon, zoom):
    n = 2.0 ** zoom
    xt = (lon + 180.0) / 360.0 * n
    lat_r = math.radians(lat)
    yt = (1.0 - math.log(math.tan(lat_r) + 1.0 / math.cos(lat_r)) / math.pi) / 2.0 * n
    return xt, yt

def latlon_to_tile(lat, lon, zoom):
    lat_rad = math.radians(lat)
    n = 2.0 ** zoom
    xtile = int((lon + 180.0) / 360.0 * n)
    ytile = int((1.0 - math.log(math.tan(lat_rad) + (1 / math.cos(lat_rad))) / math.pi) / 2.0 * n)
    return xtile, ytile

def safeTimerCallback(timer, func):
    if hasattr(timer, "callback"):
        try:
            timer.callback.append(func)
            return None
        except Exception as e:
            print("[TheWeather] safeTimerCallback: .callback.append faalde:", e)
    return safeSignalConnect(timer.timeout, func)


def main(session, **kwargs):
    try:
        if not os.path.exists(CFG_DIR):
            os.makedirs(CFG_DIR)
            print("[TheWeather] Folder created successfully: %s" % CFG_DIR)
    except OSError as e:
        print("[TheWeather] Failed to create folder: %s" % str(e))

    global icoonpath, backgroundpath, backgroundAutoWeather, holidayBackgroundsEnabled, _restartInProgress
    _restartInProgress = False
    
    global SavedLokaleWeer
    SavedLokaleWeer = []
    locdirsave = CFG_DIR + "/TheWeather.cfg"
    if os.path.exists(locdirsave):
        with io.open(locdirsave, "rb") as f:
            raw = f.read()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1252")
        for line in text.splitlines():
            location = line.rstrip()
            SavedLokaleWeer.append(location)

    locdirsave = CFG_DIR + "/iconpack.cfg"
    if os.path.exists(locdirsave):
        for line in readLines(locdirsave):
            icoonpath = line.rstrip()

    locdirsave = CFG_DIR + "/TheWeather_bg.cfg"
    if os.path.exists(locdirsave):
        with open(locdirsave) as f:
            val = f.read().strip()
            if val == "AUTO":
                backgroundAutoWeather = True
            elif val and os.path.exists(val):
                backgroundpath = val

    locdirsave = CFG_DIR + "/TheWeather_holidays.cfg"
    if os.path.exists(locdirsave):
        with open(locdirsave) as f:
            holidayBackgroundsEnabled = f.read().strip() != "0"

    location = None
    locdirsave = CFG_DIR + "/TheWeather_last.cfg"
    if os.path.exists(locdirsave):
        for line in readLines(locdirsave):
            location = line.rstrip()

    if location and getLocWeer(location):
        session.open(sevendays)
    elif location and not checkInternet():
        session.open(MessageBox, _("Whoops!\nSlow or no Internet connection\nPlease try again"), MessageBox.TYPE_INFO)
    else:
        session.open(localcityscreen)

OVERLAY_CONTAINER_WIDTH = 450     #overlay patch w
OVERLAY_CONTAINER_HEIGHT = 60
OVERLAY_MARGIN_RIGHT = 0          #size from screen rightside
OVERLAY_Y = 0                     #size from above

OVERLAY_RAIN_X = 60               #value higher = -->
OVERLAY_RAIN_Y = 6
OVERLAY_RAIN_WIDTH = 260
OVERLAY_RAIN_HEIGHT = 34          #textframe

OVERLAY_TEMP_X = 320              #value higher = -->
OVERLAY_TEMP_Y = 2                #Temp value
OVERLAY_TEMP_WIDTH = 160
OVERLAY_TEMP_HEIGHT = 44          

class TempOverlay(Screen):
    def __init__(self, session):
        cur_w = getDesktop(0).size().width()
        if not cur_w:
            cur_w = sz_w or 1920
        skin = """
        <screen name="TempOverlay" position=\"""" + str(cur_w - S(OVERLAY_CONTAINER_WIDTH) - S(OVERLAY_MARGIN_RIGHT)) + """,""" + str(S(OVERLAY_Y)) + """" size=\"""" + str(S(OVERLAY_CONTAINER_WIDTH)) + "," + str(S(OVERLAY_CONTAINER_HEIGHT)) + """" flags="wfNoBorder" backgroundColor="transparent">
        <widget name="overlay_rain" position=\"""" + str(S(OVERLAY_RAIN_X)) + "," + str(S(OVERLAY_RAIN_Y)) + """" size=\"""" + str(S(OVERLAY_RAIN_WIDTH)) + "," + str(S(OVERLAY_RAIN_HEIGHT)) + """" valign="center" halign="center" zPosition="1" font="Regular;""" + str(S(24)) + """" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-1,-1"/>
        <widget name="overlay_temp" position=\"""" + str(S(OVERLAY_TEMP_X)) + "," + str(S(OVERLAY_TEMP_Y)) + """" size=\"""" + str(S(OVERLAY_TEMP_WIDTH)) + "," + str(S(OVERLAY_TEMP_HEIGHT)) + """" valign="center" halign="center" zPosition="1" font="Regular;""" + str(S(36)) + """" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
        </screen>"""
        Screen.__init__(self, session)
        self.skin = skin
        self["overlay_temp"] = Label("")
        self["overlay_rain"] = Label("")
        self._fetchBusy = False
        self._fetchResult = None
        self._fetchStad = None
        self._fetchPollTimer = eTimer()
        self._fetchPollConn = safeTimerCallback(self._fetchPollTimer, self._fetchPoll)
        self._rainBusy = False
        self._rainResult = None
        self._rainPollTimer = eTimer()
        self._rainPollConn = safeTimerCallback(self._rainPollTimer, self._rainPoll)
        self.refreshTimer = eTimer()
        self._refreshTimerConn = safeTimerCallback(self.refreshTimer, self.refresh)
        self.refreshTimer.start(5000, True)
        self.rainTimer = eTimer()
        self._rainTimerConn = safeTimerCallback(self.rainTimer, self.refreshRain)
        self.rainTimer.start(5000, True)
        self.visTimer = eTimer()
        self._visTimerConn = safeTimerCallback(self.visTimer, _overlayCheckVisibility)
        self.visTimer.start(1000, False)

    def refresh(self):
        global lockaaleStad
        stad = None
        try:
            stad = lockaaleStad
            if not stad:
                locdirsave = CFG_DIR + "/TheWeather_last.cfg"
                if os.path.exists(locdirsave):
                    for line in readLines(locdirsave):
                        stad = line.rstrip()
        except Exception as e:
            print("[TheWeather] TempOverlay.refresh: error:", e)
        if not stad:
            self._restartRefreshTimer(5 * 60 * 1000)
            return
        if weatherCacheIsFresh(stad):
            self._applyWeather(stad)
            return
        if self._fetchBusy:
            return
        self._fetchBusy = True
        self._fetchResult = None
        self._fetchStad = stad
        t = threading.Thread(target=self._fetchWorker, args=(stad,))
        t.daemon = True
        t.start()
        self._fetchPollTimer.start(500, False)

    def _fetchWorker(self, stad):
        try:
            prefetchWeather(stad)
            self._fetchResult = True
        except Exception as e:
            print("[TheWeather] TempOverlay: weer ophalen mislukt:", e)
            self._fetchResult = False

    def _fetchPoll(self):
        if self._fetchResult is None:
            return
        self._fetchPollTimer.stop()
        ok = self._fetchResult
        self._fetchResult = None
        self._fetchBusy = False
        if ok:
            self._applyWeather(self._fetchStad)
        else:
            self._restartRefreshTimer(5 * 60 * 1000)

    def _applyWeather(self, stad):
        
        try:
            if weatherCacheIsFresh(stad) and getLocWeer(stad):
                _updateOverlayFromWeatherData()
        except Exception as e:
            print("[TheWeather] TempOverlay._applyWeather: error:", e)
        self._restartRefreshTimer(15 * 60 * 1000)

    def _restartRefreshTimer(self, ms):
        try:
            self.refreshTimer.start(ms, True)
        except Exception:
            pass

    def refreshRain(self):
        global lockaaleStad
        if self._rainBusy:
            return
        lat = lon = None
        try:
            lat, lon = getCoordsFromEntry(lockaaleStad)
        except Exception as e:
            print("[TheWeather] TempOverlay.refreshRain: error:", e)
        self._rainBusy = True
        self._rainResult = None
        t = threading.Thread(target=self._rainWorker, args=(lat, lon))
        t.daemon = True
        t.start()
        self._rainPollTimer.start(500, False)

    def _rainWorker(self, lat, lon):
        try:
            self._rainResult = ("ok", getRainNowcast(lat, lon))
        except Exception as e:
            print("[TheWeather] TempOverlay: regen ophalen mislukt:", e)
            self._rainResult = ("err", None)

    def _rainPoll(self):
        if self._rainResult is None:
            return
        self._rainPollTimer.stop()
        result = self._rainResult
        self._rainResult = None
        self._rainBusy = False
        try:
            self["overlay_rain"].setText(rainNowcastText(result[1]))
        except Exception as e:
            print("[TheWeather] TempOverlay._rainPoll: error:", e)
        try:
            self.rainTimer.start(3 * 60 * 1000, True)
        except Exception:
            pass

RADAR_TILE_CACHE = "/tmp/TheWeather/osmcache"
RADAR_TILE_CACHE_TTL = 24 * 3600     # OSM base tiles: 1 day
RADAR_DOWNLOAD_WORKERS = 4           # parallel downloads

def _downloadTile(url, path, headers, cacheSeconds=0):
    if cacheSeconds:
        try:
            if os.path.getsize(path) > 0 and time.time() - os.path.getmtime(path) < cacheSeconds:
                return path
        except OSError:
            pass
    req = urllib2.Request(url, data=None, headers=headers)
    handler = urllib2.urlopen(req, timeout=10)
    try:
        data = handler.read()
    finally:
        try:
            handler.close()
        except Exception:
            pass
    if not data:
        raise IOError("empty tile")
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.rename(tmp, path)
    return path

def _downloadParallel(jobs, workers=RADAR_DOWNLOAD_WORKERS):
    # jobs: list of (key, url, path, headers, cacheSeconds) -> {key: path or None}
    results = {}
    lock = threading.Lock()
    todo = list(jobs)

    def worker():
        while True:
            with lock:
                if not todo:
                    return
                key, url, path, headers, cacheSeconds = todo.pop(0)
            try:
                res = _downloadTile(url, path, headers, cacheSeconds)
            except Exception as e:
                print("[TheWeather] tile download error:", key, e)
                res = None
            with lock:
                results[key] = res

    threads = []
    for i in range(min(workers, len(jobs))):
        t = threading.Thread(target=worker)
        t.daemon = True
        t.start()
        threads.append(t)
    for t in threads:
        t.join()
    return results

def _pruneTileCache():
    try:
        if not os.path.exists(RADAR_TILE_CACHE):
            os.makedirs(RADAR_TILE_CACHE)
            return
        now = time.time()
        for f in os.listdir(RADAR_TILE_CACHE):
            p = os.path.join(RADAR_TILE_CACHE, f)
            try:
                if now - os.path.getmtime(p) > RADAR_TILE_CACHE_TTL:
                    os.remove(p)
            except OSError:
                pass
    except Exception as e:
        print("[TheWeather] tile cache prune error:", e)

class RadarScreen(Screen):
    GRID = 3
    CELL_HD = 250 #radar size
    CELL_SD = 165 #radar size
    BASE_ZOOM_OVERRIDE = None  # radar zoom 7, 10, 12

    def __init__(self, session, lat=51.05, lon=3.72, zoom=7, cityname=""):
        Screen.__init__(self, session)
        self.skinName = ["RadarScreen"]
        AddNewScreen(self)
        self.onClose.append(lambda: RemoveScreen(self))
        
        baseWidgets = ""
        overlayWidgets = ""
        if sz_w > 1800:
            cell = self.CELL_HD
            x0, y0 = 959, 160 #radar pos
            self.gridX0, self.gridY0, self.cellSize, self.markerSize = x0, y0, cell, 20
            for row in range(self.GRID):
                for col in range(self.GRID):
                    px, py = x0 + col * cell, y0 + row * cell
                    baseWidgets += '<widget name="radarBase_%s_%s" position="%s,%s" size="%s,%s" zPosition="1" transparent="1" alphatest="blend" scale="1"/>' % (row, col, px, py, cell, cell)
                    overlayWidgets += '<widget name="radarOverlay_%s_%s" position="%s,%s" size="%s,%s" zPosition="2" transparent="1" alphatest="blend" scale="1"/>' % (row, col, px, py, cell, cell)
            markerPix = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/buttons/marker%s.png" % self.markerSize
            overlayWidgets += '<widget name="radarMarker" pixmap="%s" position="%s,%s" size="%s,%s" zPosition="3" transparent="1" alphatest="blend" />' % (markerPix, x0, y0, self.markerSize, self.markerSize)
            self.skin = """
                <screen name="RadarScreen" position="center,center" size="1920,1080" flags="wfNoBorder" title="Rain radar">
                """ + baseWidgets + overlayWidgets + """
                <widget name="zoomList" position="1719,192" size="100,480" scrollbarMode="showOnDemand" selectionPixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/list/list10030.png"/>\n
                <widget name="zoomTitle" position="1719,157" size="190,36" zPosition="2" font="Regular;32" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,112" size="1920,3" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline3.png" position="0,1010" size="1920,3" zPosition="1"/>
                <widget source="global.CurrentTime" render="Label" position="1482,914" size="225,45" transparent="1" zPosition="3" font="Regular;28" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                <widget source="session.VideoPicture" render="Pig" position="30,160" size="720,405" backgroundColor="#ff000000" zPosition="1"/>
                <widget source="session.CurrentService" render="Label" position="30,125" size="720,36" zPosition="1" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" font="Regular;28" noWrap="1" valign="center" halign="center"><convert type="ServiceName">Name</convert></widget>
                <widget name="attribution" position="10,990" size="600,25" font="Regular;16" transparent="1" foregroundColor="#00ffffff" backgroundColor="#00202020"/>
                <widget name="radar" position="957,115" size="500,42" valign="center" halign="left" zPosition="3" font="Regular;36" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="lastUpdate" position="959,920" size="400,36" zPosition="1" font="Regular;28" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red34.png" position="192,1022" size="34,34" alphatest="blend"/>
                <widget name="key_red" position="242,1015" size="370,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow34.png" position="1200,1022" size="34,34" alphatest="blend"/>
                <widget name="key_yellow" position="1250,1015" size="600,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/blue34.png" position="1500,1022" size="34,34" alphatest="blend"/>
                <widget name="key_blue" position="1550,1015" size="370,48" zPosition="1" font="Regular;40" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                </screen>"""
        else:
            cell = self.CELL_SD
            x0, y0 = 639, 127 #radar pos
            self.gridX0, self.gridY0, self.cellSize, self.markerSize = x0, y0, cell, 14
            for row in range(self.GRID):
                for col in range(self.GRID):
                    px, py = x0 + col * cell, y0 + row * cell
                    baseWidgets += '<widget name="radarBase_%s_%s" position="%s,%s" size="%s,%s" zPosition="1" transparent="1" alphatest="blend" scale="1"/>' % (row, col, px, py, cell, cell)
                    overlayWidgets += '<widget name="radarOverlay_%s_%s" position="%s,%s" size="%s,%s" zPosition="2" transparent="1" alphatest="blend" scale="1"/>' % (row, col, px, py, cell, cell)
            markerPix = "/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/" + SHARED_PACK + "/buttons/marker%s.png" % self.markerSize
            overlayWidgets += '<widget name="radarMarker" pixmap="%s" position="%s,%s" size="%s,%s" zPosition="3" transparent="1" alphatest="blend" />' % (markerPix, x0, y0, self.markerSize, self.markerSize)
            self.skin = """
                <screen name="RadarScreen" position="center,center" size="1280,720" flags="wfNoBorder" title="Rain radar">
                """ + baseWidgets + overlayWidgets + """
                <widget name="zoomList" position="1140,151" size="66,336" scrollbarMode="showOnDemand" selectionPixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/list/list6640.png"/>\n
                <widget name="zoomTitle" position="1140,123" size="135,32" zPosition="2" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,88" size="1280,2" zPosition="1"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/borders/smallline2.png" position="0,648" size="1280,2" zPosition="1"/>
                <widget source="global.CurrentTime" render="Label" position="988,609" size="150,55" transparent="1" zPosition="1" font="Regular;16" foregroundColor="#00ffffff" backgroundColor="#00202020" valign="center" halign="right"><convert type="ClockToText">Format:%-H:%M</convert></widget>
                <widget source="session.VideoPicture" render="Pig" position="85,120" size="417,243" backgroundColor="#ff000000" zPosition="1"/>
                <widget source="session.CurrentService" render="Label" position="85,93" size="417,32" zPosition="1" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" font="Regular;28" noWrap="1" valign="center" halign="center"><convert type="ServiceName">Name</convert></widget>
                <widget name="attribution" position="10,620" size="500,17" font="Regular;12" transparent="1" foregroundColor="#00ffffff" backgroundColor="#00202020"/>
                <widget name="radar" position="640,93" size="350,32" valign="center" halign="left" zPosition="3" font="Regular;24" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <widget name="lastUpdate" position="639,626" size="400,25" font="Regular;16" transparent="1" foregroundColor="#00ffffff" backgroundColor="#00202020"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/red26.png" position="145,663" size="26,26" alphatest="blend"/>
                <widget name="key_red" position="185,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/yellow26.png" position="700,663" size="26,26" alphatest="blend"/>
                <widget name="key_yellow" position="735,663" size="280,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                <ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/TheWeather/""" + SHARED_PACK + """/buttons/blue26.png" position="970,663" size="26,26" alphatest="blend"/>
                <widget name="key_blue" position="1010,663" size="220,32" zPosition="1" font="Regular;24" halign="left" foregroundColor="#00ffffff" backgroundColor="#00202020" transparent="1" shadowColor="black" shadowOffset="-2,-2"/>
                </screen>"""

        self.skin = scaleSkin(self.skin)
        for row in range(self.GRID):
            for col in range(self.GRID):
                self["radarBase_%s_%s" % (row, col)] = Pixmap()
                self["radarOverlay_%s_%s" % (row, col)] = Pixmap()

        self["radarMarker"] = Pixmap()
        self["attribution"] = Label(_("Weather data by RainViewer"))
        self["radar"] = Label(toStr(cityname) if cityname else _("Radar Screen"))
        self["lastUpdate"] = Label("")
        self["key_red"] = Label(_("Exit"))
        self["key_yellow"] = Label(_("Pause"))
        self.ZOOM_LEVELS = RADAR_ZOOM_LEVELS
        self.zoomIndex = self.ZOOM_LEVELS.index(14)
        
        if os.path.exists(RADAR_ZOOM_CFG):
            try:
                with open(RADAR_ZOOM_CFG) as f:
                    savedZoom = int(f.read().strip())
                if savedZoom in self.ZOOM_LEVELS:
                    self.zoomIndex = self.ZOOM_LEVELS.index(savedZoom)
            except Exception as e:
                print("[TheWeather] radarzoom cfg read error:", e)
        self.BASE_ZOOM_OVERRIDE = self.ZOOM_LEVELS[self.zoomIndex]
        self["key_blue"] = Label(_("Map zoom: %s") % self.ZOOM_LEVELS[self.zoomIndex])
        
        # native sizes: the selection bar (list10030.png, 100x30) is not scaled on WQHD
        zoomItemHeight = 40 if sz_w > 1800 else 28
        zoomFontSize = 32 if sz_w > 1800 else 24
        zoomWidth = 100 if sz_w > 1800 else 66
        zoomYOffset = -4 if sz_w > 1800 else -3
        self.zoomRes = []
        for z in self.ZOOM_LEVELS:
            self.zoomRes.append([str(z), MultiContentEntryText(
                pos=(0, zoomYOffset), size=(zoomWidth, zoomItemHeight), font=0,   
                flags=RT_HALIGN_CENTER | RT_VALIGN_CENTER, text=str(z))])
        
        self["zoomList"] = MenuList(self.zoomRes, False, eListboxPythonMultiContent)
        try:
            self["zoomList"].l.setItemHeight(zoomItemHeight)
            self["zoomList"].l.setFont(0, gFont("Regular", zoomFontSize))
        except Exception as e:
            print("[TheWeather] zoomList font/height error:", e)
        self["zoomList"].moveToIndex(self.zoomIndex)
        self["zoomTitle"] = Label(_("Zoom"))
        self["actions"] = ActionMap(["OkCancelActions", "ColorActions", "DirectionActions", "NumberActions"], {
            "cancel": self.close,
            "red": self.close,
            "yellow": self.togglePause,
            "up": self.zoomUp,
            "down": self.zoomDown,
            "ok": self.confirmZoom,
            "blue": self.confirmZoom,
            "left": lambda: self.pan(-1, 0),
            "right": lambda: self.pan(1, 0),
            "4": lambda: self.pan(-1, 0),
            "6": lambda: self.pan(1, 0),
            "8": lambda: self.pan(0, -1),
            "2": lambda: self.pan(0, 1),
            "5": lambda: self.pan(0, 0),
        }, -1)

        self.lat = lat
        self.lon = lon
        self.homeLat, self.homeLon = lat, lon
        self.panX = 0
        self.panY = 0
        self.zoom = zoom
        self.frameFiles = []
        self.currentFrameIndex = 0
        self.animTimerStarted = False
        self.paused = False
        self.overlayShown = False
        self.fetchBusy = False
        self._radarThread = None
        self._radarResult = None
        self._radarError = None
        self._radarPollTimer = None
        self._radarPollTimerConn = None
        self._closed = False

        self.refreshTimer = eTimer()
        self._refreshTimerConn = safeTimerCallback(self.refreshTimer, self.startFetch)
        self.refreshTimer.start(10 * 60 * 1000, False)

        self.animTimer = eTimer()
        self._animTimerConn = safeTimerCallback(self.animTimer, self.nextFrame)

        self.loadDelayTimer = eTimer()
        self._loadDelayTimerConn = safeTimerCallback(self.loadDelayTimer, self._doZoomFetch)
        self.panTimer = eTimer()
        self._panTimerConn = safeTimerCallback(self.panTimer, self.startFetch)

        self.tmpDir = "/tmp/TheWeather"
        if not os.path.exists(self.tmpDir):
            os.makedirs(self.tmpDir)
        _pruneTileCache()
        self.onClose.append(self.cleanupFrames)

        self.onLayoutFinish.append(self.startFetch)
        
    def cleanupFrames(self):
        for f in os.listdir(self.tmpDir):
            if f.startswith("theweather_frame"):
                try:
                    os.remove(os.path.join(self.tmpDir, f))
                except Exception:
                    pass
       
    def startFetch(self):
        if self.fetchBusy or self._closed:
            return
        self["radarMarker"].hide()
        self.fetchBusy = True
        self.animTimer.stop()
        self.animTimerStarted = False
        self["lastUpdate"].setText(_("Loading radar..."))
        self._radarResult = None
        self._radarError = None
        self._radarThread = threading.Thread(target=self._fetchTilesWorker)
        self._radarThread.daemon = True
        self._radarThread.start()
        if self._radarPollTimer is None:
            self._radarPollTimer = eTimer()
            self._radarPollTimerConn = safeTimerCallback(self._radarPollTimer, self._pollRadarWorker)
        self._radarPollTimer.start(200, False) 

    def _currentZoomIndex(self):
        try:
            current = self["zoomList"].getCurrent()
            return self.ZOOM_LEVELS.index(int(current[0]))
        except Exception:
            return self.zoomIndex

    def zoomUp(self):
        self["zoomList"].up()
        idx = self._currentZoomIndex()
        self["key_blue"].setText(_("Map zoom: %s") % self.ZOOM_LEVELS[idx])

    def zoomDown(self):
        self["zoomList"].down()
        idx = self._currentZoomIndex()
        self["key_blue"].setText(_("Map zoom: %s") % self.ZOOM_LEVELS[idx])

    def confirmZoom(self):
        if self.fetchBusy:
            self["key_blue"].setText(_("Please wait..."))
            return
        idx = self._currentZoomIndex()
        newZoom = self.ZOOM_LEVELS[idx]
        self.zoomIndex = idx
        self.BASE_ZOOM_OVERRIDE = None if newZoom == self.zoom else newZoom
        self.pendingZoomLabel = newZoom
        self.fetchBusy = True
        self["key_blue"].setText(_("Loading..."))
        try:
            with open(RADAR_ZOOM_CFG, "w") as f:
                f.write(str(newZoom))
        except Exception as e:
            print("[TheWeather] radarzoom cfg write error:", e)
        self.panX = 0
        self.panY = 0
        self.loadDelayTimer.start(50, True)

    def togglePause(self):
        if self.paused:
            self.animTimer.start(1600, False)  #picspeed radar
            self["key_yellow"].setText(_("Pause"))
        else:
            self.animTimer.stop()
            self["key_yellow"].setText(_("Play"))
        self.paused = not self.paused
    
    def pan(self, dx, dy):
        if self.fetchBusy:
            return
        if dx == 0 and dy == 0:
            self.panX = 0
            self.panY = 0
        else:
            self.panX += dx
            self.panY += dy
        self.panTimer.start(700, True)
    
    def _doZoomFetch(self):
        self.fetchBusy = False
        self.startFetch()
        self["key_blue"].setText(_("Map zoom: %s") % self.pendingZoomLabel)
    
    def _fetchTilesWorker(self):
        
        try:
            braHeaders = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/70.0.3538.77 Safari/537.36'}
            osmHeaders = {'User-Agent': 'TheWeather-Enigma2Plugin/1.0 (https://www.linuxsat-support.com/thread/150741-theweather-plugin-v3-x-py2-py3-deb-ipk/)'}

            centerX, centerY = latlon_to_tile(self.lat, self.lon, self.zoom)
            baseZoom = self.BASE_ZOOM_OVERRIDE if self.BASE_ZOOM_OVERRIDE else self.zoom
            baseCenterX, baseCenterY = latlon_to_tile(self.lat, self.lon, baseZoom)
            baseCenterX += self.panX
            baseCenterY += self.panY
            shift = 2.0 ** (self.zoom - baseZoom)
            centerX += int(round(self.panX * shift))
            centerY += int(round(self.panY * shift))
            xt, yt = latlon_to_tilef(self.homeLat, self.homeLon, baseZoom)
            marker = (xt - (baseCenterX - 1), yt - (baseCenterY - 1))
            req = urllib2.Request("https://api.rainviewer.com/public/weather-maps.json", data=None, headers=braHeaders)
            handler = urllib2.urlopen(req, timeout=10)
            meta = json.loads(handler.read())
            pastFrames = meta["radar"]["past"][-8:]
            nowcastFrames = meta["radar"].get("nowcast", [])
            allFrames = pastFrames + nowcastFrames
            frameTimes = [frame.get("time") for frame in allFrames]
            frameIsForecast = [False] * len(pastFrames) + [True] * len(nowcastFrames)

            if not os.path.exists(self.tmpDir):
                os.makedirs(self.tmpDir)

            if not os.path.exists(RADAR_TILE_CACHE):
                os.makedirs(RADAR_TILE_CACHE)
            baseJobs = []
            for row in range(self.GRID):
                for col in range(self.GRID):
                    tx = baseCenterX + (col - 1)
                    ty = baseCenterY + (row - 1)
                    osmUrl = "https://tile.openstreetmap.org/%s/%s/%s.png" % (baseZoom, tx, ty)
                    basePath = "%s/osm_%s_%s_%s.png" % (RADAR_TILE_CACHE, baseZoom, tx, ty)
                    baseJobs.append(((row, col), osmUrl, basePath, osmHeaders, RADAR_TILE_CACHE_TTL))
            baseFiles = {}
            for key, path in _downloadParallel(baseJobs).items():
                if path:
                    baseFiles[key] = path

            frameJobs = []
            for i, frame in enumerate(allFrames):
                for row in range(self.GRID):
                    for col in range(self.GRID):
                        tx = centerX + (col - 1)
                        ty = centerY + (row - 1)
                        radarUrl = "https://tilecache.rainviewer.com%s/256/%s/%s/%s/2/1_1.png" % (frame["path"], self.zoom, tx, ty)
                        framePath = "%s/theweather_frame%s_%s_%s.png" % (self.tmpDir, i, row, col)
                        frameJobs.append(((i, row, col), radarUrl, framePath, braHeaders, 0))
            frameResults = _downloadParallel(frameJobs)

            frameFiles = []
            for i in range(len(allFrames)):
                cellFiles = {}
                for row in range(self.GRID):
                    for col in range(self.GRID):
                        cellFiles[(row, col)] = frameResults.get((i, row, col))
                mislukt = sum(1 for v in cellFiles.values() if v is None)
                if mislukt > 0:
                    print("[TheWeather] DEBUG frame %s (%s): %s/9 tegels mislukt" % (i, "forecast" if frameIsForecast[i] else "past", mislukt))
                frameFiles.append(cellFiles)

            self._radarResult = {
                "baseFiles": baseFiles,
                "frameFiles": frameFiles,
                "frameTimes": frameTimes,
                "frameIsForecast": frameIsForecast,
                "marker": marker,
            }
        except Exception as e:
            self._radarError = e
            print("[TheWeather] RadarScreen worker error:", e)

    def placeMarker(self, marker):
        w = self["radarMarker"]
        if w.instance is None:
            return
        if not marker or not (0.0 <= marker[0] < self.GRID and 0.0 <= marker[1] < self.GRID):
            w.hide()
            return
        x = S(self.gridX0 + int(marker[0] * self.cellSize) - self.markerSize // 2)
        y = S(self.gridY0 + int(marker[1] * self.cellSize) - self.markerSize // 2)
        w.instance.move(ePoint(x, y))
        w.show()
    
    def _pollRadarWorker(self):
        if self._closed:
            return
        if self._radarResult is None and self._radarError is None:
            return 

        self._radarPollTimer.stop()

        if self._radarError is not None:
            self.fetchBusy = False
            self["lastUpdate"].setText(_("Radar niet beschikbaar"))
            self["key_blue"].setText(_("Map zoom: %s") % self.ZOOM_LEVELS[self.zoomIndex])
            self._radarError = None
            return

        result = self._radarResult
        self._radarResult = None
        try:
            for (row, col), path in result["baseFiles"].items():
                pix = safeLoadPNG(path)
                if pix is not None:
                    self["radarBase_%s_%s" % (row, col)].instance.setPixmap(pix)
                    self["radarBase_%s_%s" % (row, col)].show()
            self.placeMarker(result.get("marker"))

            self.frameFiles = result["frameFiles"]
            self.frameTimes = result["frameTimes"]
            self.frameIsForecast = result["frameIsForecast"]
            self.fetchBusy = False
            self["key_blue"].setText(_("Map zoom: %s") % self.ZOOM_LEVELS[self.zoomIndex])
            self.startAnimation()
        except Exception as e:
            self.fetchBusy = False
            self["key_blue"].setText(_("Map zoom: %s") % self.ZOOM_LEVELS[self.zoomIndex])
            print("[TheWeather] RadarScreen render error:", e)
    
    def close(self, *args):
        self._closed = True
        self.refreshTimer.stop()
        self.animTimer.stop()
        if self._radarPollTimer is not None:
            self._radarPollTimer.stop()
        self.panTimer.stop()
        RemoveScreen(self)
        Screen.close(self, *args)

    def startAnimation(self):
        if not self.frameFiles:
            return
        if self.paused:
            return
        self.currentFrameIndex = 0
        self.showFrame(self.currentFrameIndex)
        if not self.animTimerStarted:
            self.animTimerStarted = True
            self.animTimer.start(1600, False) #picspeed radar

    def showFrame(self, index):
        try:
            ts = self.frameTimes[index]
            if ts is not None:
                label = _("Forecast: ") if self.frameIsForecast[index] else _("Radar: ")
                self["lastUpdate"].setText(label + time.strftime("%H:%M", time.localtime(ts)))
        except Exception as e:
            print("[TheWeather] showFrame time error:", e)
        cellFiles = self.frameFiles[index]
        for (row, col), path in cellFiles.items():
            if path:
                pix = safeLoadPNG(path)
                if pix is not None:
                    widget = self["radarOverlay_%s_%s" % (row, col)]
                    widget.instance.setPixmap(pix)
                    if not self.overlayShown:
                        widget.show()
        self.overlayShown = True

    def nextFrame(self):
        if not self.frameFiles:
            return
        self.currentFrameIndex = (self.currentFrameIndex + 1) % len(self.frameFiles)
        self.showFrame(self.currentFrameIndex)

def autostart(reason, **kwargs):
    global _overlayScreen, _overlayMode, _overlaySession
    print("[TheWeather] autostart aangeroepen, reason=%s, session=%s" % (reason, kwargs.get("session")))
    if reason == 0:
        session = kwargs.get("session")
        if session is None:
            print("[TheWeather] autostart: geen session in kwargs, stoppen")
            return
        _overlaySession = session
        try:
            _overlayMode = _readOverlayConfig()
            print("[TheWeather] autostart: _overlayMode=%s" % _overlayMode)
            _overlayScreen = session.instantiateDialog(TempOverlay)
            print("[TheWeather] autostart: _overlayScreen aangemaakt: %s" % _overlayScreen)
            _overlayCheckVisibility()
        except Exception as e:
            print("[TheWeather] autostart: error setting up overlay:", e)
    elif reason == 1:
        print("[TheWeather] autostart: reason=1, opruimen /tmp/TheWeather")
        shutil.rmtree("/tmp/TheWeather", ignore_errors=True)

def _mainMenu(menuid, **kwargs):
    try:
        if menuid == "mainmenu" and config.plugins.TheWeather.mainmenu.value:
            return [("TheWeather", main, "theweather", 45)]
    except Exception:
        pass
    return []

def Plugins(path, **kwargs):
    return [
        PluginDescriptor(name="TheWeather", description="WeatherInfo",
                            icon="Images/weerinfo.png",
                            where=[PluginDescriptor.WHERE_EXTENSIONSMENU, PluginDescriptor.WHERE_PLUGINMENU], fnc=main),
        PluginDescriptor(name="TheWeather", description="WeatherInfo", where=PluginDescriptor.WHERE_MENU, fnc=_mainMenu),
        PluginDescriptor(where=PluginDescriptor.WHERE_SESSIONSTART, fnc=autostart),
    ]