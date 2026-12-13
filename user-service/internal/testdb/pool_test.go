package testdb

import (
	"strings"
	"testing"
)

func TestPoolIsolatesAccountsAndCleansUpAfterServiceOutage(t *testing.T) {
	outer := Pool(t)
	const insert = `INSERT INTO users(user_id, email, password_hash) VALUES ('owner', 'owner@example.test', 'fixture')`
	if _, err := outer.Exec(t.Context(), insert); err != nil {
		t.Fatal(err)
	}
	var schema string
	t.Run("closed service pool", func(t *testing.T) {
		inner := Pool(t)
		if err := inner.QueryRow(t.Context(), "SHOW search_path").Scan(&schema); err != nil || !strings.HasPrefix(schema, "lens_identity_") {
			t.Fatal("expected private identity schema", err)
		}
		if _, err := inner.Exec(t.Context(), insert); err != nil {
			t.Fatal(err)
		}
		inner.Close()
	})
	var preserved, removed bool
	if err := outer.QueryRow(t.Context(), `SELECT EXISTS (SELECT FROM users WHERE user_id='owner'), to_regnamespace($1) IS NULL`, schema).Scan(&preserved, &removed); err != nil || !preserved || !removed {
		t.Fatal("expected outer account to survive and inner schema to be gone", preserved, removed, err)
	}
}
