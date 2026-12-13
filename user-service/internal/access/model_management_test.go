package access_test

import (
	"context"
	"testing"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/app"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/auth"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/testdb"
)

func TestPublisherReceivesTrainingDataPermissions(t *testing.T) {
	ctx := context.Background()
	pool := testdb.Pool(t)
	identity := app.New(pool, auth.Config{})
	if err := identity.Users.Bootstrap(ctx, "publisher@example.test", "tutorial-only-password"); err != nil {
		t.Fatal(err)
	}
	user, _, err := identity.Auth.LoginWithPassword(ctx, "publisher@example.test", "tutorial-only-password", "test-client")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "INSERT INTO user_groups (user_id, group_code) VALUES ($1, 'publisher')", user.ID); err != nil {
		t.Fatal(err)
	}
	for _, code := range []string{"training_data.read", "training_data.export"} {
		allowed, checkErr := identity.Access.Check(ctx, user.ID, code)
		if checkErr != nil || !allowed {
			t.Fatalf("publisher is missing %s: allowed=%v err=%v", code, allowed, checkErr)
		}
	}
}

func TestModelAdministrationCanBeRevokedIndependently(t *testing.T) {
	ctx := context.Background()
	pool := testdb.Pool(t)
	identity := app.New(pool, auth.Config{})
	if err := identity.Users.Bootstrap(ctx, "model-admin@example.test", "tutorial-only-password"); err != nil {
		t.Fatal(err)
	}
	if err := identity.Access.InitializeAdmin(ctx, "model-admin@example.test"); err != nil {
		t.Fatal(err)
	}
	user, _, err := identity.Auth.LoginWithPassword(ctx, "model-admin@example.test", "tutorial-only-password", "test-client")
	if err != nil {
		t.Fatal(err)
	}
	allowed, err := identity.Access.Check(ctx, user.ID, "models.manage")
	if err != nil || !allowed {
		t.Fatal("model permission migration did not reach the administrator", allowed, err)
	}
	if _, err = pool.Exec(ctx, "DELETE FROM group_permissions WHERE group_code='admin' AND permission_code='models.manage'"); err != nil {
		t.Fatal(err)
	}
	allowed, err = identity.Access.Check(ctx, user.ID, "models.manage")
	if err != nil || allowed {
		t.Fatal("model grant did not revoke immediately", allowed, err)
	}
	allowed, err = identity.Access.Check(ctx, user.ID, "users.manage")
	if err != nil || !allowed {
		t.Fatal("independent personnel permission was changed", allowed, err)
	}
	if err = identity.Access.InitializeAdmin(ctx, user.Email); err == nil {
		t.Fatal("initialization unexpectedly ran again")
	}
	allowed, err = identity.Access.Check(ctx, user.ID, "models.manage")
	if err != nil || allowed {
		t.Fatal("initialization restored a revoked model grant", allowed, err)
	}
}
