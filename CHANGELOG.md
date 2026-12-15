# Changelog

## WM 1.10.6
- Wersja, rewizja i zdjęcie wypełniają prawą stronę szerszej karty produktu. Planista wyróżnia niezapisane formularze na żółto, chroni wyjście i zachowuje szkice między zakładkami.

## WM 1.10.5
- Zdjęcie produktu na wydruku zlecenia i partii ma 40 × 36 mm zamiast 20 × 18 mm. Bez obwódki i pustego pola, gdy nie ma zdjęcia.

## WM 1.10.4
- Kliknięcie w pole surowca lub półproduktu rozwija listę. W składzie produktu filtr „Tylko nieprzypisane” jest domyślnie włączony.

## WM 1.10.3
- W Surowcach dodatkowe pola są w zwijanym panelu nad stopką; w Produktach oznaczenie i nazwa, a także wersja i rewizja, są obok siebie.

## WM 1.10.2
- Karta półproduktu mieści maksymalnie pięć kolumn operacji; na węższym ekranie zmniejsza ich liczbę.

## WM 1.10.1
- Operacje na karcie półproduktu są widoczne w dwóch lub trzech kolumnach dopasowanych do szerokości.

## WM 1.10.0
- Wiercenie i gwintowanie: średnica lub rozmiar gwintu oraz opcjonalna liczba otworów na sztukę. Wariant można dodać do słownika albo tylko do wybranego półproduktu.

## WM 1.1.7
- Stopka odróżnia zalecane wydanie WMM od zgodności API, a link i QR wskazują to samo zalecane APK.

## WM 1.1.6
- WMM dostaje plan półproduktów na partię i małe zdjęcie produktu w szczegółach zlecenia. Postęp nadal zapisuje się łącznie.

## WM 1.1.5
- Edycja zlecenia: miniatura produktu przy nazwie w Danych podstawowych. Kliknięcie powiększa zdjęcie z kartoteki.

## WM 1.1.4
- Podsumowanie po zalogowaniu rozróżnia kolorem pilne sprawy, przypomnienia, dyspozycje, narzędzia i wiadomości. Kliknięcie przenosi do wskazanej pozycji.

## WM 1.1.3
- Domyślna karta partii nie drukuje rysunków rozkroju. Można je włączyć w Ustawienia → Planista.
- Zlecenie podzielone na partie drukuje wyłącznie osobne, kompletne karty robocze partii. Tabela półproduktów, ilości i rozkrój dotyczą danej partii, a numer zlecenia i rezerwacje pozostają wspólne.

## WM 1.1.2
- Edytor zlecenia: zakładka Partie, lista w Realizacji oraz podgląd planu operacji dla wybranej partii.
- Karta A4: osobna strona początkowa i nagłówek dla każdej partii, z numerem zlecenia i ilością.

## WM 1.1.1
- Karta A4 z podziałem zlecenia pokazuje osobno listę odcinków i rozkrój sztang każdej partii. Rezerwacje materiałowe pozostają wspólne.

## WM 1.1.0
- Planista: równy lub ręczny podział zlecenia na partie, bez duplikatów zleceń i rezerwacji.
- Karta A4 pokazuje ilość każdej partii i miejsce na odhaczenie na papierze.
- Podsumowanie po zalogowaniu przypomina o nieprzekazanych do druku kartach i terminach. Progi edytuje się w Ustawienia → Planista.

## Wersja 0.2 - 2026-05-29

### Najważniejsze zmiany
- Program lepiej pilnuje aktywnego folderu ROOT i pokazuje, z jakich plików korzystają moduły.
- Dodano wygodniejsze zarządzanie dostępem do modułów według rangi użytkownika.
- Dodano tryb podglądu/gościa oraz logowanie z poziomu głównego okna programu.
- Dodano nową rangę „Kierownik”.

### Dyspozycje
- Dodano wygodniejsze tworzenie i edycję dyspozycji.
- Dodano możliwość zamykania dyspozycji z okna edycji.
- Dodano wyszukiwarkę obiektów przy dyspozycjach dla narzędzi i maszyn.
- Zamknięte dyspozycje są wyszarzone i przenoszone na dół listy.
- Nowe dyspozycje mogą migać wolniej, a dyspozycje po terminie szybciej na czerwono.
- Dodano ustawienia kolorów i częstotliwości migania dyspozycji.

### Narzędzia
- Poprawiono czytelność listy narzędzi.
- Dodano kolory postępu narzędzi.
- Poprawiono wyświetlanie czasu wizyt: godziny, dni, miesiące zamiast samych godzin.
- Dodano informacje o ostatnio zakończonej wizycie, osobie kończącej, łącznym czasie wizyt i liczbie wizyt.
- Dodano przygotowanie pod drukowanie karty narzędzia.

### Maszyny
- Dodano wyszukiwarkę w module Maszyny.
- Poprawiono obsługę dyspozycji dla maszyn.

### Ustawienia
- Dodano zakładkę Statystyki z czytelnym podglądem danych programu.
- Dodano zakładkę Opinie, w której można podejrzeć opinie wysłane przez użytkowników.
- Dodano szybką zmianę motywu z poziomu głównego okna programu.

### Techniczne
- Dodano pierwszy silnik statystyk działający tylko do odczytu.
- Poprawiono zapisywanie opinii do aktywnego folderu danych.
- Uporządkowano część ścieżek, żeby moduły częściej korzystały z aktywnego ROOT zamiast folderu programu.
