package testutil

import (
	"bufio"
	"fmt"
	"io"
	"net"
	"net/mail"
	"net/textproto"
	"regexp"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
)

// Mailbox speaks SMTP on a task-owned loopback socket; no external mail is sent.
type Mailbox struct {
	Address  string
	Reject   atomic.Bool
	mutex    sync.Mutex
	messages []*mail.Message
}

func NewMailbox(t *testing.T) *Mailbox {
	t.Helper()
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	mailbox := &Mailbox{Address: listener.Addr().String()}
	var connections sync.WaitGroup
	stopped := make(chan struct{})
	go func() {
		defer close(stopped)
		for {
			connection, err := listener.Accept()
			if err != nil {
				return
			}
			connections.Add(1)
			go func() {
				defer connections.Done()
				defer connection.Close()
				reader := textproto.NewReader(bufio.NewReader(connection))
				fmt.Fprint(connection, "220 localhost test SMTP\r\n")
				for {
					line, err := reader.ReadLine()
					if err != nil {
						return
					}
					switch {
					case strings.HasPrefix(line, "EHLO"), strings.HasPrefix(line, "HELO"), strings.HasPrefix(line, "MAIL FROM:"), strings.HasPrefix(line, "RCPT TO:"):
						fmt.Fprint(connection, "250 OK\r\n")
					case line == "DATA":
						fmt.Fprint(connection, "354 End with a dot\r\n")
						body, err := reader.ReadDotBytes()
						if err != nil {
							return
						}
						if mailbox.Reject.Load() {
							fmt.Fprint(connection, "451 synthetic delivery failure\r\n")
							continue
						}
						message, err := mail.ReadMessage(strings.NewReader(string(body)))
						if err != nil {
							t.Error(err)
							return
						}
						mailbox.mutex.Lock()
						mailbox.messages = append(mailbox.messages, message)
						mailbox.mutex.Unlock()
						fmt.Fprint(connection, "250 Captured\r\n")
					case line == "QUIT":
						fmt.Fprint(connection, "221 Bye\r\n")
						return
					default:
						fmt.Fprint(connection, "500 Unsupported\r\n")
					}
				}
			}()
		}
	}()
	t.Cleanup(func() { listener.Close(); <-stopped; connections.Wait() })
	return mailbox
}

func (mailbox *Mailbox) CodeFor(t *testing.T, email string) string {
	t.Helper()
	mailbox.mutex.Lock()
	defer mailbox.mutex.Unlock()
	for index := len(mailbox.messages) - 1; index >= 0; index-- {
		message := mailbox.messages[index]
		if message.Header.Get("To") != email {
			continue
		}
		body, err := io.ReadAll(message.Body)
		if err != nil {
			t.Fatal(err)
		}
		code := regexp.MustCompile(`\b[0-9]{6}\b`).FindString(string(body))
		if code == "" {
			t.Fatal("captured message has no verification code")
		}
		return code
	}
	t.Fatal("no message for test recipient", email)
	return ""
}

func (mailbox *Mailbox) LastMessage() *mail.Message {
	mailbox.mutex.Lock()
	defer mailbox.mutex.Unlock()
	return mailbox.messages[len(mailbox.messages)-1]
}
