package mail

import (
	"context"
	"net/mail"
	"regexp"
	"testing"
	"time"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/testutil"
)

func TestSMTPMessageAndFailure(t *testing.T) {
	mailbox := testutil.NewMailbox(t)
	sender := SMTPSettings{Address: mailbox.Address, From: "Lens <noreply@example.test>", TLSMode: "none"}
	if err := sender.Send(context.Background(), "recipient@example.test", "register", "001234"); err != nil {
		t.Fatal(err)
	}
	if code := mailbox.CodeFor(t, "recipient@example.test"); code != "001234" {
		t.Fatal("leading zero lost", code)
	}
	message := mailbox.LastMessage()
	if message.Header.Get("From") != sender.From || message.Header.Get("Subject") != "Lens register code" || message.Header.Get("Content-Type") != "text/plain; charset=UTF-8" {
		t.Fatal("incorrect email headers", message.Header)
	}
	mailbox.Reject.Store(true)
	if err := sender.Send(context.Background(), "recipient@example.test", "register", "123456"); err == nil {
		t.Fatal("SMTP rejection was ignored")
	}
}

func TestSMTPMessageHasDeliveryHeaders(t *testing.T) {
	mailbox := testutil.NewMailbox(t)
	sender := SMTPSettings{Address: mailbox.Address, From: "Lens <noreply@example.test>", TLSMode: "none"}
	started := time.Now().Truncate(time.Second)
	var previousID string
	for range 2 {
		if err := sender.Send(context.Background(), "recipient@example.test", "register", "001234"); err != nil {
			t.Fatal(err)
		}
		message := mailbox.LastMessage()
		sentAt, err := mail.ParseDate(message.Header.Get("Date"))
		if err != nil || sentAt.Before(started) || sentAt.After(time.Now()) {
			t.Fatalf("message needs its actual origination date: %q", message.Header.Get("Date"))
		}
		messageID := message.Header.Get("Message-ID")
		if !regexp.MustCompile(`^<[a-zA-Z0-9_-]+@example\.test>$`).MatchString(messageID) || messageID == previousID {
			t.Fatalf("message needs a unique sender-domain identifier: %q", messageID)
		}
		previousID = messageID
		if message.Header.Get("MIME-Version") != "1.0" {
			t.Fatal("message needs MIME-Version for its declared UTF-8 content")
		}
	}
}
