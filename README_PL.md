# Disclaimer

Heatmi Local jest niezależną, nieoficjalną integracją dla Home Assistant. Projekt nie jest powiązany z producentem pomp ciepła Heatmi ani firmą Tuya, nie jest przez nich autoryzowany, wspierany ani sponsorowany.

Nazwy i znaki towarowe należą do ich odpowiednich właścicieli i zostały użyte wyłącznie w celu określenia kompatybilności urządzeń.

---

![Heatmi Local](custom_components/heatmi_local/brand/logo.png)

[English](README.md)

## O projekcie

Heatmi Local to integracja umożliwiająca lokalne monitorowanie i sterowanie pompami ciepła Heatmi za pomocą Home Assistant.

Komunikacja odbywa się bezpośrednio w sieci lokalnej, bez konieczności korzystania z chmury Tuya podczas normalnej pracy.

## Najważniejsze funkcje

- Lokalna komunikacja z pompą ciepła.
- Monitorowanie i sterowanie strefami grzewczymi oraz CWU.
- Obsługa krzywych grzewczych.
- Monitorowanie procesu odszraniania (Defrost).
- Dostęp do parametrów pracy i konfiguracji pompy ciepła.
- Dedykowany panel sterowania i karty termostatów.
- Konfigurowalne skróty temperatury.
- Edycja nazw parametrów oraz import i eksport słowników użytkownika.
- Konfigurowalne interwały odczytu.
- Automatyczne odzyskiwanie połączenia.
- Obsługa wielu pomp ciepła.
- Rozbudowana diagnostyka.
- Obsługa języka polskiego i angielskiego.

## Wymagania

- Home Assistant 2026.1.0 lub nowszy.
- Kompatybilna pompa ciepła Heatmi wykorzystująca protokół Tuya 3.3.
- Dostęp do urządzenia w sieci lokalnej.
- Adres IP, Device ID oraz Local Key urządzenia.

Zalecane jest przypisanie pompie ciepła stałego adresu IP w routerze.

## Kompatybilność

Integracja została opracowana dla pomp ciepła Heatmi. Dostępność poszczególnych funkcji i parametrów może zależeć od modelu urządzenia, wersji oprogramowania sterownika oraz konfiguracji instalacji grzewczej.

## Instalacja

### Marketplace (Home Assistant 2026.11 i nowsze)

Po udostępnieniu pierwszego publicznego wydania:

1. Przejdź do **Ustawienia → Marketplace** i wybierz opcję dodania repozytorium z linku (**Add from link**).
2. Połącz konto GitHub, jeśli pojawi się taki monit, i wprowadź poniższy adres repozytorium.
3. Otwórz Heatmi Local, zainstaluj integrację i uruchom ponownie Home Assistant.

### HACS (Home Assistant 2026.1–2026.10)

1. Dodaj poniższe repozytorium w HACS jako repozytorium niestandardowe, wybierając kategorię **Integration**.
2. Pobierz Heatmi Local i uruchom ponownie Home Assistant.

Adres repozytorium:

https://github.com/PrzemekZA/HeatmiLocal

Heatmi Local nie znajduje się jeszcze w domyślnym katalogu. Po pierwszym publicznym wydaniu należy skorzystać z instalacji jako repozytorium niestandardowe.

Więcej informacji: [dokumentacja Marketplace](https://www.home-assistant.io/integrations/marketplace/) lub [dokumentacja HACS](https://hacs.xyz/).

### Instalacja ręczna

1. Pobierz integrację z repozytorium GitHub.
2. Skopiuj katalog `heatmi_local` do katalogu `custom_components` w Home Assistant.
3. Uruchom ponownie Home Assistant.

## Pozyskiwanie Device ID i Local Key

Do lokalnej komunikacji z pompą ciepła wymagany jest identyfikator urządzenia (Device ID) oraz lokalny klucz szyfrowania (Local Key).

Dane te można uzyskać za pośrednictwem platformy deweloperskiej Tuya.

1. Upewnij się, że pompa ciepła została dodana do aplikacji Tuya Smart lub Smart Life.
2. Utwórz konto na [Tuya Developer Platform](https://iot.tuya.com/).
3. Utwórz projekt typu Smart Home, wybierając centrum danych odpowiednie dla regionu swojego konta.
4. Powiąż konto aplikacji Tuya Smart lub Smart Life z utworzonym projektem za pomocą kodu QR.
5. Odszukaj pompę ciepła na liście urządzeń i skopiuj jej Device ID.
6. Korzystając z API Explorer i funkcji Query Device Details (lub Query Device Details in Bulk), pobierz informacje o urządzeniu, w tym wartość pola `local_key`.

Szczegółowe instrukcje:

- [Tuya – konfiguracja projektu Smart Home](https://developer.tuya.com/en/docs/iot/Platform_Configuration_smarthome?id=Kamcgamwoevrx)
- [Tuya – dokumentacja API danych urządzenia (Get device details)](https://developer.tuya.com/en/docs/cloud/device-management?id=K9g6rfntdz78a)
- [Tuya Local – instrukcja ręcznego pozyskiwania Device ID i Local Key](https://github.com/make-all/tuya-local/blob/main/DEVICE_DETAILS.md)

Alternatywnie można skorzystać z narzędzia [TinyTuya](https://github.com/jasonacox/tinytuya), które umożliwia pobranie identyfikatorów i lokalnych kluczy urządzeń przypisanych do konta Tuya.

Dostęp do usług chmurowych Tuya jest potrzebny podczas pozyskiwania tych danych tą metodą, ale nie jest wymagany podczas normalnej pracy integracji.

Ponowne sparowanie pompy ciepła z aplikacją Tuya może spowodować zmianę Local Key.

**Local Key jest poufną informacją i nie należy go udostępniać osobom trzecim.**

## Konfiguracja

Przejdź do **Ustawienia → Urządzenia i usługi → Dodaj integrację** i wyszukaj **Heatmi Local**.

Wprowadź następujące dane:

| Parametr | Opis |
|---|---|
| Nazwa urządzenia | Nazwa wyświetlana w Home Assistant |
| Adres IP | Lokalny adres IP pompy ciepła |
| Device ID | Identyfikator urządzenia Tuya |
| Local Key | Lokalny klucz szyfrowania Tuya |
| Port TCP | Domyślnie 6668 |

Po zatwierdzeniu konfiguracji integracja automatycznie rozpocznie synchronizację danych z pompą ciepła.

Dane połączenia można później zmienić bez usuwania integracji.

## Panel sterowania

Heatmi Local udostępnia dedykowany panel dostępny z bocznego menu Home Assistant, umożliwiający wygodne monitorowanie i sterowanie instalacją grzewczą.

Karty termostatów można również umieszczać na własnych dashboardach Home Assistant.

## Ustawienia

Panel ustawień integracji umożliwia:

- zmianę interwałów odczytu danych,
- dostosowanie nazw parametrów i wartości słownikowych,
- import i eksport słownika użytkownika.

Oryginalne dane słownikowe urządzenia pozostają niezmienione.

## Zgłaszanie błędów i propozycji

Wszelkie błędy, sugestie oraz propozycje nowych funkcjonalności można zgłaszać w sekcji [GitHub Issues](https://github.com/PrzemekZA/HeatmiLocal/issues).

W przypadku problemów prosimy o podanie modelu pompy ciepła, wersji Home Assistant, wersji integracji oraz dołączenie odpowiedniego raportu diagnostycznego.

**Nie publikuj swojego Local Key ani innych poufnych danych dostępowych.**

## Licencja

Oprogramowanie jest udostępniane na licencji [GNU General Public License w wersji 3 (GPL-3.0-only)](LICENSE).

Korzystanie, modyfikowanie i rozpowszechnianie, również w celach komercyjnych, jest dozwolone na warunkach tej licencji. Rozpowszechniane wersje zmodyfikowane muszą spełniać wymagania GPLv3 dotyczące udostępniania kodu źródłowego i warunków licencji.
