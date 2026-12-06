# Homebrew formula template: the release workflow fills in the version and checksum
# and publishes it to github.com/Mrgabriel88/homebrew-tap as Formula/qbt-stats.rb
class QbtStats < Formula
  desc "Statistics dashboard for qBittorrent: history, world map, peers, hall of fame"
  homepage "https://github.com/Mrgabriel88/qbt-stats"
  url "https://github.com/Mrgabriel88/qbt-stats/releases/download/v@VERSION@/qbt-stats-@VERSION@.tar.gz"
  sha256 "@SHA256@"
  license "MIT"

  depends_on "python@3.15"

  def install
    libexec.install "qbt_stats.py", "qbtstats", "dashboard.html", "world.json", "install.py", "static"
    python = formula_opt_bin("python@3.15")/"python3.15"
    (bin/"qbt-stats").write <<~SH
      #!/bin/bash
      exec "#{python}" "#{libexec}/qbt_stats.py" "$@"
    SH
    # saves settings such as an API key, port or qBittorrent address (see qbt-stats-config --help)
    (bin/"qbt-stats-config").write <<~SH
      #!/bin/bash
      exec "#{python}" "#{libexec}/install.py" --settings-only "$@"
    SH
  end

  service do
    run [opt_bin/"qbt-stats"]
    keep_alive true
    log_path var/"log/qbt-stats.log"
    error_log_path var/"log/qbt-stats.log"
  end

  def caveats
    <<~EOS
      Start it, also at every login:
        brew services start qbt-stats
      Then open http://localhost:8899

      qBittorrent's Web UI must be on (Options → Web UI). If it asks for a login, either tick
      "Bypass authentication for clients on localhost", or save an API key (qBittorrent 5.2+):
        qbt-stats-config --api-key && brew services restart qbt-stats
      Other settings: qbt-stats-config --help

      If you also installed qbt-stats with install.py, remove that one first:
        python3 install.py --uninstall
    EOS
  end

  test do
    assert_match version.to_s, shell_output("#{bin}/qbt-stats --version")
  end
end
