package main

import (
	"bytes"
	"compress/gzip"
	"encoding/base64"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
)

const (
	dataTagStart = `<script type="application/json" id="data">`
	dataTagEnd   = `</script>`
	sheetCount   = 422
)

type card struct {
	Code   string `json:"code"`
	Name   string `json:"name"`
	Series string `json:"series"`
	Set    string `json:"set"`
	Has    *bool  `json:"has"`
	Sheet  *int   `json:"sh"`
	Pos    *int   `json:"pos"`
	High   *int   `json:"hk"`
	High2  int    `json:"hs"`
}

func main() {
	htmlPath := flag.String("html", "index.html", "path to the app HTML file")
	sheetsPath := flag.String("sheets", "sheets", "path to the local card-image sheets")
	flag.Parse()

	cards, err := readCatalog(*htmlPath)
	if err != nil {
		fail(err)
	}
	if err := validateCards(cards, *sheetsPath); err != nil {
		fail(err)
	}

	fmt.Printf("Validated %d cards and their bundled image references.\n", len(cards))
}

func fail(err error) {
	fmt.Fprintln(os.Stderr, "catalog check:", err)
	os.Exit(1)
}

func readCatalog(htmlPath string) ([]card, error) {
	html, err := os.ReadFile(htmlPath)
	if err != nil {
		return nil, fmt.Errorf("read %s: %w", htmlPath, err)
	}

	start := bytes.Index(html, []byte(dataTagStart))
	if start < 0 {
		return nil, errors.New("embedded card data script was not found")
	}
	start += len(dataTagStart)
	end := bytes.Index(html[start:], []byte(dataTagEnd))
	if end < 0 {
		return nil, errors.New("embedded card data script is not closed")
	}

	encoded := strings.TrimSpace(string(html[start : start+end]))
	compressed, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil {
		return nil, fmt.Errorf("decode embedded card data: %w", err)
	}

	reader, err := gzip.NewReader(bytes.NewReader(compressed))
	if err != nil {
		return nil, fmt.Errorf("open compressed card data: %w", err)
	}
	defer reader.Close()

	raw, err := io.ReadAll(reader)
	if err != nil {
		return nil, fmt.Errorf("decompress card data: %w", err)
	}

	var cards []card
	if err := json.Unmarshal(raw, &cards); err != nil {
		return nil, fmt.Errorf("parse card data JSON: %w", err)
	}
	if len(cards) == 0 {
		return nil, errors.New("card data is empty")
	}
	return cards, nil
}

func validateCards(cards []card, sheetsPath string) error {
	seen := make(map[string]struct{}, len(cards))
	for i, c := range cards {
		if strings.TrimSpace(c.Code) == "" || strings.TrimSpace(c.Series) == "" || strings.TrimSpace(c.Set) == "" {
			return fmt.Errorf("card %d is missing its code, series, or set", i)
		}
		if c.Has == nil {
			return fmt.Errorf("card %q is missing the has field", c.Code)
		}

		key := c.Code + "\x00" + c.Set
		if _, exists := seen[key]; exists {
			return fmt.Errorf("duplicate card identity %q in set %q", c.Code, c.Set)
		}
		seen[key] = struct{}{}

		if c.High != nil {
			if *c.High < 0 {
				return fmt.Errorf("card %q has a negative high-resolution image position", c.Code)
			}
			name := "hi_ggo.jpg"
			if c.High2 != 0 {
				name = "hi_ggo2.jpg"
			}
			if err := requireFile(sheetsPath, name, c.Code); err != nil {
				return err
			}
			continue
		}
		if !*c.Has {
			continue
		}
		if c.Sheet == nil || c.Pos == nil {
			return fmt.Errorf("card %q is missing its bundled sheet or position", c.Code)
		}
		if *c.Sheet < 0 || *c.Sheet >= sheetCount {
			return fmt.Errorf("card %q references invalid sheet index %d", c.Code, *c.Sheet)
		}
		if *c.Pos < 0 || *c.Pos >= sheetCapacity(*c.Sheet) {
			return fmt.Errorf("card %q has invalid position %d on sheet %d", c.Code, *c.Pos, *c.Sheet)
		}
		if err := requireFile(sheetsPath, fmt.Sprintf("sheet_%02d.jpg", *c.Sheet), c.Code); err != nil {
			return err
		}
	}
	return nil
}

func sheetCapacity(index int) int {
	switch {
	case index < 35:
		return 32 * 24
	case index < 134:
		return 24 * 18
	default:
		return 12 * 8
	}
}

func requireFile(directory, name, code string) error {
	info, err := os.Stat(filepath.Join(directory, name))
	if err != nil {
		return fmt.Errorf("card %q references missing image sheet %q: %w", code, name, err)
	}
	if !info.Mode().IsRegular() {
		return fmt.Errorf("card %q image sheet %q is not a regular file", code, name)
	}
	return nil
}
