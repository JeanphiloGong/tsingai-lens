package auth_test

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/app"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/challenge"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/testdb"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/testutil"
)

func TestPasswordChangeRecoveryAndDisable(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	pool := testdb.Pool(t)
	mailbox := testutil.NewMailbox(t)
	var err error
	identity := app.New(pool, emailConfig(mailbox))
	password := "tutorial-only-password"
	if err = identity.Users.Bootstrap(ctx, "operator@example.test", password); err != nil {
		t.Fatal(err)
	}
	if err = identity.Access.InitializeAdmin(ctx, "operator@example.test"); err != nil {
		t.Fatal(err)
	}
	admin, adminToken, err := identity.Auth.LoginWithPassword(ctx, "operator@example.test", password, "test-client")
	if err != nil {
		t.Fatal(err)
	}
	email := "recovery-race@example.test"
	// A verified fixture isolates credential locking; browser tests cover actual signup.
	if _, err = pool.Exec(ctx, `INSERT INTO users(user_id,email,password_hash,email_verified_at) SELECT 'recovery-race',$1,password_hash,now() FROM users WHERE user_id=$2`, email, admin.ID); err != nil {
		t.Fatal(err)
	}
	user, token, err := identity.Auth.LoginWithPassword(ctx, email, password, "test-client")
	if err != nil {
		t.Fatal(err)
	}
	challengeID, err := identity.Auth.IssueEmailChallenge(ctx, email, "password_reset", "race-test")
	if err != nil {
		t.Fatal(err)
	}
	code := mailbox.CodeFor(t, email)
	selfResult, resetResult := make(chan error, 1), make(chan error, 1)
	go func() { selfResult <- identity.Auth.ChangePassword(ctx, token, password, "self-changed-password") }()
	go func() {
		err := identity.Auth.ResetPassword(ctx, challenge.Proof{ID: challengeID, Email: email, Code: code, ClientIP: "race-test"}, "recovered-password")
		resetResult <- err
	}()
	if err = <-resetResult; err != nil {
		t.Fatal(err)
	}
	if err = <-selfResult; err != nil && !errors.Is(err, domain.ErrUnauthenticated) {
		t.Fatal(err)
	}
	if _, err = identity.Sessions.Resolve(ctx, token); !errors.Is(err, domain.ErrUnauthenticated) {
		t.Fatal("old session survived recovery", err)
	}
	_, token, err = identity.Auth.LoginWithPassword(ctx, email, "recovered-password", "test-client")
	if err != nil {
		t.Fatal("stale self-change overwrote recovery", err)
	}
	disableResult := make(chan error, 1)
	go func() {
		selfResult <- identity.Auth.ChangePassword(ctx, token, "recovered-password", "another-self-password")
	}()
	go func() {
		_, err := identity.Users.UpdateUserStatus(ctx, adminToken, user.ID, false)
		disableResult <- err
	}()
	if err = <-disableResult; err != nil {
		t.Fatal(err)
	}
	if err = <-selfResult; err != nil && !errors.Is(err, domain.ErrUnauthenticated) {
		t.Fatal(err)
	}
	if _, err = identity.Sessions.Resolve(ctx, token); !errors.Is(err, domain.ErrUnauthenticated) {
		t.Fatal("disabled session survived", err)
	}
	if _, _, err = identity.Auth.LoginWithPassword(ctx, email, "another-self-password", "test-client"); !errors.Is(err, domain.ErrUnauthenticated) {
		t.Fatal("disabled account logged in", err)
	}
}
