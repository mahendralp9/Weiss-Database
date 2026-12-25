package main

import (
	"bytes"
	"compress/gzip"
	"encoding/base64"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestReadCatalog(t *testing.T) {
	var compressed bytes.Buffer
	writer := gzip.NewWriter(&compressed)
	if _, err := writer.Write([]byte(`[{"code":"A/01","name":"Card","series":"Series","set":"Set","has":false}]`)); err != nil {
		t.Fatal(err)
	}
	if err := writer.Close(); err != nil {
		t.Fatal(err)
	}

	html := dataTagStart + base64.StdEncoding.EncodeToString(compressed.Bytes()) + dataTagEnd
	path := filepath.Join(t.TempDir(), "index.html")
	if err := os.WriteFile(path, []byte(html), 0600); err != nil {
		t.Fatal(err)
	}

	cards, err := readCatalog(path)
	if err != nil {
		t.Fatal(err)
	}
	if len(cards) != 1 || cards[0].Code != "A/01" {
		t.Fatalf("unexpected decoded catalog: %#v", cards)
	}
}

func TestValidateAllowsSameCodeInDifferentSets(t *testing.T) {
	sheets := t.TempDir()
	makeFile(t, sheets, "sheet_134.jpg")
	has := true
	sheet, pos := 134, 0
	cards := []card{
		{Code: "A/01", Name: "Card", Series: "Series", Set: "Set A", Has: &has, Sheet: &sheet, Pos: &pos},
		{Code: "A/01", Name: "Card", Series: "Series", Set: "Set B", Has: &has, Sheet: &sheet, Pos: &pos},
	}

	if err := validateCards(cards, sheets); err != nil {
		t.Fatal(err)
	}
}

func TestValidateRejectsDuplicateIdentity(t *testing.T) {
	has := false
	c := card{Code: "A/01", Name: "Card", Series: "Series", Set: "Set", Has: &has}
	err := validateCards([]card{c, c}, t.TempDir())
	if err == nil || !strings.Contains(err.Error(), "duplicate card identity") {
		t.Fatalf("expected duplicate identity error, got %v", err)
	}
}

func TestValidateRejectsOutOfRangeSheetPosition(t *testing.T) {
	has := true
	sheet, pos := 134, 96
	c := card{Code: "A/01", Name: "Card", Series: "Series", Set: "Set", Has: &has, Sheet: &sheet, Pos: &pos}
	err := validateCards([]card{c}, t.TempDir())
	if err == nil || !strings.Contains(err.Error(), "invalid position") {
		t.Fatalf("expected invalid position error, got %v", err)
	}
}

func makeFile(t *testing.T, directory, name string) {
	t.Helper()
	if err := os.WriteFile(filepath.Join(directory, name), nil, 0600); err != nil {
		t.Fatal(err)
	}
}
