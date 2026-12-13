// Package testdb provisions private PostgreSQL schemas for integration tests.
package testdb

import (
	"context"
	"crypto/rand"
	"net/url"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// Pool keeps real commits and concurrent connections local to one test.
func Pool(t *testing.T) *pgxpool.Pool {
	t.Helper()
	raw := os.Getenv("TEST_USER_DATABASE_URL")
	if raw == "" {
		t.Skip("set TEST_USER_DATABASE_URL to a disposable *_test database")
	}
	dsn, err := url.Parse(raw)
	if err != nil || (dsn.Scheme != "postgres" && dsn.Scheme != "postgresql") || !strings.HasSuffix(dsn.Path, "_test") {
		t.Fatal("TEST_USER_DATABASE_URL must name a disposable PostgreSQL *_test database")
	}
	name := "lens_identity_" + strings.ToLower(rand.Text())
	query := dsn.Query()
	query.Set("search_path", name)
	dsn.RawQuery = query.Encode()
	config, err := pgxpool.ParseConfig(dsn.String())
	if err != nil || config.ConnConfig.Database != strings.TrimPrefix(dsn.Path, "/") {
		t.Fatal("invalid TEST_USER_DATABASE_URL")
	}
	ctx := t.Context()
	// A test can deliberately close the service pool to exercise an outage.
	owner, err := pgx.ConnectConfig(ctx, config.ConnConfig.Copy())
	if err != nil {
		t.Fatal("connect to the identity test database", err)
	}
	t.Cleanup(func() { owner.Close(context.Background()) })
	var database string
	if err := owner.QueryRow(ctx, "SELECT current_database()").Scan(&database); err != nil || database != config.ConnConfig.Database {
		t.Fatal("unexpected identity test database", err)
	}
	ident := pgx.Identifier{name}.Sanitize()
	if _, err := owner.Exec(ctx, "CREATE SCHEMA "+ident); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		cleanup, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		if _, err := owner.Exec(cleanup, "DROP SCHEMA "+ident+" CASCADE"); err != nil {
			t.Error(err)
		}
	})
	var current string
	if err := owner.QueryRow(ctx, "SHOW search_path").Scan(&current); err != nil || current != name {
		t.Fatal("test schema is not active", err)
	}
	// Use the same migrations as the service without putting the DSN in argv.
	cmd := exec.CommandContext(ctx, "goose", "-env", "none", "-dir", "../../migrations", "-table", name+".goose_db_version", "up")
	cmd.Env = append(os.Environ(), "GOOSE_DRIVER=postgres", "GOOSE_DBSTRING="+dsn.String())
	if err := cmd.Run(); err != nil {
		t.Fatalf("migrate identity test schema with goose: %v", err)
	}
	pool, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	return pool
}
