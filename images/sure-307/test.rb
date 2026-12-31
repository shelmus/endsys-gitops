# Behavior test for the SimpleFIN redirect backport (we-promise/sure PR #6638)
# against the real Provider::Simplefin#get_accounts in a booted Sure image.
#
#   docker run --rm -i --network none --entrypoint bundle "$image" exec ruby - < test.rb
#
# Offline and synthetic only: no database, no real bridge, no real credentials.
# Part A uses a loopback HTTP server, so the real HTTParty request path (pinned
# connection adapter, URL Basic auth) is exercised. Part B replaces only the
# transport (Provider::Simplefin.get) plus the clock and sleep, to cover https,
# the cap, the time budget and the retry interplay deterministically.
# Exit status is non-zero if any check fails.

ENV["SECRET_KEY_BASE"] ||= "0" * 64
ENV["SELF_HOSTED"] = "true"            # loopback bridges are allowed when self-hosted
ENV["RAILS_LOG_LEVEL"] = "fatal"
ENV["SIMPLEFIN_MAX_REDIRECTS"] = "4"           # initializer must parse this ...
ENV["SIMPLEFIN_REDIRECT_TIME_BUDGET"] = "soon" # ... and ignore this invalid one
require "/rails/config/environment"
require "socket"
require "base64"

$results = []
def check(name)
  yield
  $results << [ :pass, name ]
  puts "PASS  #{name}"
rescue Exception => e # rubocop:disable Lint/RescueException
  $results << [ :fail, name ]
  puts "FAIL  #{name}\n      #{e.class}: #{e.message.lines.first&.strip}"
end

class CheckFailed < StandardError; end
def assert(cond, msg) = (raise CheckFailed, msg unless cond)
def assert_eq(exp, act, msg) = assert(exp == act, "#{msg}: expected #{exp.inspect}, got #{act.inspect}")

def expect_error(type)
  yield
  raise CheckFailed, "expected SimplefinError(#{type}), got no error"
rescue Provider::Simplefin::SimplefinError => e
  assert_eq type, e.error_type, "error_type (message: #{e.message})"
  e
end

USER = "synthuser"
PASS = "synth-secret-0001"
BASIC = "Basic #{Base64.strict_encode64("#{USER}:#{PASS}")}"
ACCOUNTS = { errors: [], accounts: [ { id: "ACT-synthetic-1", name: "Synthetic Checking", currency: "USD", balance: "123.45", transactions: [] } ] }.freeze

# Debug-log calls are recorded, not written (no database here).
$debug_log = []
DebugLogEntry.define_singleton_method(:capture) { |**kw| $debug_log << kw; nil }

# Provider with fake clock and sleep: sleep advances the clock and is recorded.
def provider(clock: [ 1000.0 ], sleeps: [])
  p = Provider::Simplefin.new
  p.define_singleton_method(:sleep) { |s| sleeps << s; clock[0] += s.to_f; 0 }
  p.define_singleton_method(:monotonic_now) { clock[0] }
  p
end

def with_config(max: :keep, budget: :keep)
  x = Rails.configuration.x.simplefin
  old = [ x.max_redirects, x.redirect_time_budget ]
  x.max_redirects = max unless max == :keep
  x.redirect_time_budget = budget unless budget == :keep
  yield
ensure
  x.max_redirects, x.redirect_time_budget = old
end

# ---------------------------------------------------------------------------
# Part A: real HTTP over loopback
# ---------------------------------------------------------------------------
class ScriptedServer
  attr_reader :port, :requests, :responses

  def initialize(responses = [])
    @responses = responses
    @requests = []
    @server = TCPServer.new("127.0.0.1", 0)
    @port = @server.addr[1]
    @thread = Thread.new { serve }
  end

  def serve
    loop do
      sock = @server.accept
      line = sock.gets.to_s
      headers = {}
      while (h = sock.gets) && h != "\r\n"
        k, v = h.split(":", 2)
        headers[k.downcase] = v.to_s.strip
      end
      @requests << { line: line.strip, auth: headers["authorization"] }
      status, extra, body = @responses.shift || [ 500, {}, "script exhausted" ]
      head = +"HTTP/1.1 #{status} X\r\nContent-Length: #{body.bytesize}\r\nConnection: close\r\n"
      extra.each { |k, v| head << "#{k}: #{v}\r\n" }
      sock.write(head + "\r\n" + body)
      sock.close
    end
  rescue IOError, Errno::EBADF
  end

  def close = (@server.close rescue nil)
end

def access_url(port) = "http://#{USER}:#{PASS}@127.0.0.1:#{port}/simplefin"

check "A1 repeated relative 307s are followed to the 200 over real HTTP" do
  srv = ScriptedServer.new([
    [ 307, { "Location" => "/simplefin/accounts?version=2&start-date=1767225600" }, "" ],
    [ 307, { "Location" => "/simplefin/accounts?version=2&start-date=1767225600" }, "" ],
    [ 307, { "Location" => "accounts?version=2&start-date=1767225600" }, "" ],
    [ 200, { "Content-Type" => "application/json" }, ACCOUNTS.to_json ]
  ])
  sleeps = []
  result = provider(sleeps: sleeps).get_accounts(access_url(srv.port), start_date: Time.utc(2026, 1, 1))
  assert_eq "ACT-synthetic-1", result[:accounts].first[:id], "account id"
  assert_eq 4, srv.requests.size, "requests sent"
  srv.requests.each_with_index do |r, i|
    assert_eq "GET /simplefin/accounts?version=2&start-date=1767225600 HTTP/1.1", r[:line], "request #{i} line"
    assert_eq BASIC, r[:auth], "request #{i} keeps the access URL's credentials"
  end
  assert_eq [ 5, 5, 5 ], sleeps, "minimum wait before each follow"
ensure
  srv&.close
end

check "A2 redirect to another port is refused (other port never contacted)" do
  other = ScriptedServer.new([ [ 200, {}, ACCOUNTS.to_json ] ])
  srv = ScriptedServer.new([ [ 307, { "Location" => "http://127.0.0.1:#{other.port}/simplefin/accounts?version=2" }, "" ] ])
  e = expect_error(:fetch_failed) { provider.get_accounts(access_url(srv.port)) }
  assert_eq 1, srv.requests.size, "origin requests"
  assert_eq 0, other.requests.size, "other-port requests"
  assert !e.message.include?(PASS), "error message must not carry the secret"
ensure
  srv&.close; other&.close
end

check "A3 redirect to another host (same port) is refused" do
  srv = ScriptedServer.new
  srv.responses.push([ 307, { "Location" => "http://localhost:#{srv.port}/simplefin/accounts?version=2" }, "" ],
                     [ 200, {}, ACCOUNTS.to_json ])
  expect_error(:fetch_failed) { provider.get_accounts(access_url(srv.port)) }
  assert_eq 1, srv.requests.size, "only the original request is sent"
  entry = $debug_log.last
  assert_eq "not_same_origin", entry&.dig(:metadata, :reason), "debug log reason"
  assert !entry.inspect.include?(PASS) && !entry.inspect.include?("localhost"), "debug log has no credentials or target host"
ensure
  srv&.close
end

check "A4 credentials in a Location are replaced by the connection's own" do
  srv = ScriptedServer.new
  srv.responses.push([ 307, { "Location" => "http://attacker:stolen@127.0.0.1:#{srv.port}/simplefin/accounts?version=2" }, "" ],
                     [ 200, {}, ACCOUNTS.to_json ])
  provider.get_accounts(access_url(srv.port))
  assert_eq 2, srv.requests.size, "requests"
  assert_eq [ BASIC, BASIC ], srv.requests.map { |r| r[:auth] }, "Authorization on both hops"
ensure
  srv&.close
end

# ---------------------------------------------------------------------------
# Part B: stubbed transport, fake clock
# ---------------------------------------------------------------------------
FakeResponse = Struct.new(:code, :message, :body, :headers)
def resp(code, headers = {}, body = "") = FakeResponse.new(code, "X", body, headers)
OK = -> { resp(200, {}, ACCOUNTS.to_json) }
R307 = -> { resp(307, { "location" => "/simplefin/accounts?version=2" }) }

# script is an Array of steps (consumed in order) or a Proc producing the next
# step. A step is a FakeResponse, a Proc returning one, or an exception class; each request
# costs `latency` fake seconds (the bridge holds a request before redirecting).
def stub_transport(script, clock:, latency: 0)
  calls = []
  Provider::Simplefin.define_singleton_method(:get) do |url, **opts|
    calls << { url: url, ipaddr: opts.dig(:connection_adapter_options, :ipaddr), follow: opts[:follow_redirects] }
    clock[0] += latency
    step = script.is_a?(Array) ? script.shift : script.call
    step = step.call if step.is_a?(Proc)
    raise step if step.is_a?(Class)
    step || resp(500)
  end
  calls
end

HTTPS_URL = "https://#{USER}:#{PASS}@bridge.synthetic.test/simplefin"
def fake_dns(p, answers)
  p.define_singleton_method(:resolve_addresses) { |host| (answers[host] || []).then { |a| a.is_a?(Proc) ? a.call : a } }
end

check "B1 initializer: SIMPLEFIN_MAX_REDIRECTS=4 parsed, invalid budget falls back to 360" do
  assert_eq 4, Rails.configuration.x.simplefin.max_redirects, "max_redirects"
  assert_eq nil, Rails.configuration.x.simplefin.redirect_time_budget, "redirect_time_budget"
  assert_eq 360, Provider::Simplefin.new.send(:redirect_time_budget), "effective budget"
end

check "B2 https -> http downgrade on the same host and port is refused" do
  # Explicit :8443 on both sides, so only the scheme differs (with default
  # ports the port check alone would also refuse it).
  clock = [ 0.0 ]
  calls = stub_transport([ resp(307, { "location" => "http://bridge.synthetic.test:8443/simplefin/accounts?version=2" }), OK ], clock: clock)
  p = provider(clock: clock); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
  expect_error(:fetch_failed) { p.get_accounts("https://#{USER}:#{PASS}@bridge.synthetic.test:8443/simplefin") }
  assert_eq 1, calls.size, "requests"
  assert_eq false, calls.first[:follow], "HTTParty redirect following stays off"
end

check "B3 protocol-relative and explicit :8443 redirects are refused" do
  [ "//other.synthetic.test/simplefin/accounts", "https://bridge.synthetic.test:8443/simplefin/accounts" ].each do |loc|
    clock = [ 0.0 ]
    calls = stub_transport([ resp(307, { "location" => loc }), OK ], clock: clock)
    p = provider(clock: clock); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ], "other.synthetic.test" => [ "203.0.113.20" ])
    expect_error(:fetch_failed) { p.get_accounts(HTTPS_URL) }
    assert_eq 1, calls.size, "requests for #{loc}"
  end
end

check "B4 https same-origin 307 chain succeeds; credentials and pinned address kept" do
  clock = [ 0.0 ]
  calls = stub_transport([ R307, R307, OK ], clock: clock, latency: 45)
  p = provider(clock: clock); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
  assert_eq "ACT-synthetic-1", p.get_accounts(HTTPS_URL)[:accounts].first[:id], "account id"
  assert_eq 3, calls.size, "requests"
  assert calls.all? { |c| c[:url].start_with?("https://#{USER}:#{PASS}@bridge.synthetic.test/simplefin/accounts?version=2") }, "every hop carries the item's credentials"
  assert calls.all? { |c| c[:ipaddr] == "203.0.113.10" }, "every hop pinned to the checked address"
end

check "B5 hop target is re-checked (DNS now answers link-local) -> invalid_url" do
  clock = [ 0.0 ]
  answers = [ [ "203.0.113.10" ], [ "169.254.169.254" ] ]
  calls = stub_transport([ R307, OK ], clock: clock)
  p = provider(clock: clock); fake_dns(p, "bridge.synthetic.test" => -> { answers.shift || [] })
  expect_error(:invalid_url) { p.get_accounts(HTTPS_URL) }
  assert_eq 1, calls.size, "the rebinding hop is never sent"
end

check "B6 cap: endless 307s give up after the configured 4 follows" do
  clock = [ 0.0 ]
  $debug_log.clear
  calls = stub_transport(-> { R307.call }, clock: clock, latency: 1)
  p = provider(clock: clock); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
  e = expect_error(:fetch_failed) { p.get_accounts(HTTPS_URL) }
  assert_eq 5, calls.size, "requests (4 follows + the 5th redirect that trips the cap)"
  assert e.message.include?("still preparing"), "message: #{e.message}"
  assert_eq "max_redirects", $debug_log.last&.dig(:metadata, :reason), "debug log reason"
end

check "B7 default cap is 10 when unset" do
  with_config(max: nil) do
    clock = [ 0.0 ]
    calls = stub_transport(-> { R307.call }, clock: clock, latency: 1)
    p = provider(clock: clock); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
    expect_error(:fetch_failed) { p.get_accounts(HTTPS_URL) }
    assert_eq 11, calls.size, "requests"
  end
end

check "B8 time budget (360 s from first redirect) stops a 45 s-per-hop loop" do
  with_config(max: 100) do
    clock = [ 0.0 ]
    $debug_log.clear
    calls = stub_transport(-> { R307.call }, clock: clock, latency: 45)
    sleeps = []
    p = provider(clock: clock, sleeps: sleeps); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
    expect_error(:fetch_failed) { p.get_accounts(HTTPS_URL) }
    assert_eq "time_budget", $debug_log.last&.dig(:metadata, :reason), "debug log reason"
    assert calls.size.between?(7, 9), "requests bounded by budget, got #{calls.size}"
    assert clock[0] <= 45 + 360 + 45, "total fake time #{clock[0]} within budget + one in-flight request"
    assert_eq calls.size - 1, sleeps.size, "no wait for a hop that would start past the deadline"
  end
end

check "B9 redirect cap is shared across a 5xx retry (not reset)" do
  with_config(max: 2) do
    clock = [ 0.0 ]
    calls = stub_transport([ R307, resp(503), R307, R307, OK ], clock: clock)
    p = provider(clock: clock); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
    expect_error(:fetch_failed) { p.get_accounts(HTTPS_URL) }
    assert_eq 4, calls.size, "1st 307, 503 retried, 2nd 307, 3rd 307 trips cap of 2"
  end
end

check "B10 no 5xx backoff runs past the redirect deadline" do
  with_config(max: 100, budget: 30) do
    clock = [ 0.0 ]
    calls = stub_transport([ R307, resp(503), OK ], clock: clock)
    sleeps = []
    p = provider(clock: clock, sleeps: sleeps); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
    expect_error(:server_error) { p.get_accounts(HTTPS_URL) }
    assert_eq 2, calls.size, "503 not retried: a >=30 s backoff at t=5 would end past the 30 s budget"
    assert_eq [ 5 ], sleeps, "only the redirect wait slept"
  end
end

check "B11 network error after a redirect is retried and the 200 used" do
  clock = [ 0.0 ]
  calls = stub_transport([ R307, Errno::ECONNRESET, OK ], clock: clock)
  p = provider(clock: clock); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
  assert_eq "ACT-synthetic-1", p.get_accounts(HTTPS_URL)[:accounts].first[:id], "account id"
  assert_eq 3, calls.size, "requests"
end

check "B12 never-redirected call keeps all 3 slow 5xx retries" do
  clock = [ 0.0 ]
  calls = stub_transport([ resp(503), resp(503), resp(503), OK ], clock: clock, latency: 100)
  sleeps = []
  p = provider(clock: clock, sleeps: sleeps); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
  assert_eq "ACT-synthetic-1", p.get_accounts(HTTPS_URL)[:accounts].first[:id], "account id"
  assert_eq 4, calls.size, "requests"
  assert_eq 3, sleeps.size, "backoffs"
end

check "B13 Retry-After honored between 5 and 30 s" do
  clock = [ 0.0 ]
  stub_transport([ resp(307, { "location" => "/simplefin/accounts?version=2", "retry-after" => "12" }),
                   resp(307, { "location" => "/simplefin/accounts?version=2", "retry-after" => "999" }),
                   resp(307, { "location" => "/simplefin/accounts?version=2", "retry-after" => "1" }), OK ], clock: clock)
  sleeps = []
  p = provider(clock: clock, sleeps: sleeps); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
  p.get_accounts(HTTPS_URL)
  assert_eq [ 12, 30, 5 ], sleeps, "waits"
end

check "B14 initializer: SIMPLEFIN_MAX_REDIRECTS=0 turns following off" do
  saved = ENV.to_h.slice("SIMPLEFIN_MAX_REDIRECTS", "SIMPLEFIN_REDIRECT_TIME_BUDGET")
  ENV["SIMPLEFIN_MAX_REDIRECTS"] = "0"; ENV["SIMPLEFIN_REDIRECT_TIME_BUDGET"] = "120"
  load "/rails/config/initializers/simplefin.rb"
  assert_eq 0, Rails.configuration.x.simplefin.max_redirects, "max_redirects"
  assert_eq 120, Rails.configuration.x.simplefin.redirect_time_budget, "budget"
  clock = [ 0.0 ]
  calls = stub_transport([ R307, OK ], clock: clock)
  p = provider(clock: clock); fake_dns(p, "bridge.synthetic.test" => [ "203.0.113.10" ])
  expect_error(:fetch_failed) { p.get_accounts(HTTPS_URL) }
  assert_eq 1, calls.size, "requests"
ensure
  saved&.each { |k, v| ENV[k] = v }
  load "/rails/config/initializers/simplefin.rb"
end

passed = $results.count { |r| r[0] == :pass }
failed = $results.count { |r| r[0] == :fail }
puts "SUMMARY passed=#{passed} failed=#{failed} total=#{$results.size}"
exit(failed.zero? ? 0 : 1)
