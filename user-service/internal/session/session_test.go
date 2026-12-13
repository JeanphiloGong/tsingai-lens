package session_test

import (
	"context"
	"testing"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/app"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/auth"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/credential"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/testdb"
)

func TestStoredSession(t *testing.T) {
	ctx := context.Background()
	pool := testdb.Pool(t)
	var err error
	modules := app.New(pool, auth.Config{})
	if err = modules.Users.Bootstrap(ctx, "owner@example.test", "tutorial-only-password"); err != nil {
		t.Fatal(err)
	}
	user, sessionToken, err := modules.Auth.LoginWithPassword(ctx, "owner@example.test", "tutorial-only-password", "test-client")
	if err != nil {
		t.Fatal(err)
	}
	got, err := modules.Sessions.Resolve(ctx, sessionToken)
	if err != nil || got.ID != user.ID {
		t.Fatalf("resolve: %+v %v", got, err)
	}
	var stored string
	if err = pool.QueryRow(ctx, "SELECT token_hash FROM sessions").Scan(&stored); err != nil {
		t.Fatal(err)
	}
	if stored == sessionToken || stored != credential.TokenHash(sessionToken) {
		t.Fatal("stored token must be a SHA-256 digest")
	}
	if err = modules.Sessions.Logout(ctx, sessionToken); err != nil {
		t.Fatal(err)
	}
	if _, err = modules.Sessions.Resolve(ctx, sessionToken); err != domain.ErrUnauthenticated {
		t.Fatalf("logout: %v", err)
	}
}
