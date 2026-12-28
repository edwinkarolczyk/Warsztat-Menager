# WM Diagnostics 0.3.0 – pierwszy etap (tylko odczyt)

W panelu WM wybierz **Diagnostyka** (brygadzista lub administrator).
Skanowanie uruchamia się po otwarciu widoku i nie blokuje GUI. Można je
powtórzyć, filtrować wyniki, zaznaczyć problem, skopiować raport lub
wyeksportować go do nowego pliku JSON.

## Kontrole

- wspólne ścieżki danych Planisty, kartotek Magazynu i WMM;
- poprawny JSON, identyfikatory zleceń i kart;
- ilości zleceń i zasady nadprodukcji;
- suma partii, zapis postępu i kolejność operacji w obrębie półproduktu,
  porównanie postępu z zapisem zbiorczym;
- nieprawidłowe stany i rezerwacje, długości sztang, konflikty jednostek;
- brakujące kartoteki w aktywnych rezerwacjach i rozbieżności jednostek
  zapisanych w planie i kartotece;
- potencjalne osierocone rezerwacje z bilansu zapisanej historii ruchów;
- możliwe duplikaty kart surowców według istniejących reguł sugestii WM.

Błąd oznacza wykrytą nieprawidłowość, ostrzeżenie wymaga ręcznej
weryfikacji, a wynik „Nie sprawdzono” oznacza brak pełnych źródeł.
Historia rezerwacji może nie być kompletna i dodatnie saldo dla
nieistniejącego zlecenia nie jest podstawą do automatycznego zwolnienia
materiału. Sam rozjazd zapisanych stanów nie potwierdza błędu (np. korekty
WMM mogą być zapisane w osobnej migawce). Sprawdzanie wykorzystuje wpisy
zapisane na dysku, nie stan kontrolek lub pamięci podręcznej urządzenia.
Porównanie metadanych plików pozwala odrzucić wynik, jeśli źródła zmieniły
się podczas skanowania; nie jest to transakcyjna migawka całego systemu.
Jeśli dane się zmieniły, należy powtórzyć skan.

## WMM – wspólne API

`GET /api/v1/diagnostics` na istniejącym serwerze WM. Wymaga poprawnego
klucza parowania i aktywnej sesji użytkownika z rolą brygadzisty lub
administratora. Zwraca `200` z raportem (nawet jeśli znaleziono błędy
danych), `401` bez klucza/sesji, `403` bez uprawnień lub `500` przy
nieoczekiwanym błędzie skanowania. Nie istnieje endpoint naprawczy.
Interfejs mobilny wymaga oddzielnej integracji klienta WMM.

## Testy

```sh
python -m pytest -q tests/test_wm_diagnostics.py
# lub bez zewnętrznych zależności:
python -m unittest discover -s tests -p test_wm_diagnostics.py -v
```

Dalsze etapy: okresowe skanowanie poza otwartym widokiem, integracja
z istniejącą kolejką spisów magazynowych, Planistą/Excelem, zdjęciami
i rysunkami, kopie zapasowe, historia diagnostyki oraz audyt zdarzeń.
Naprawy będą osobną funkcją z potwierdzeniem.
