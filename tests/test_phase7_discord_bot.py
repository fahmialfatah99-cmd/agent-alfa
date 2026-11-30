"""Tes hermetik Phase 7B: ``alfa.bot.discord_bot``.

Fokus pada:
- Command handlers (slash commands)
- Event handlers (on_message, on_ready)
- Helper functions

Menggunakan ``FakeDiscordClient`` harness agar tidak butuh bot token/jaringan.
"""

import pytest

# Import modul target
import alfa.bot.discord_bot as dc_bot


@pytest.fixture
def mock_discord_env(monkeypatch):
    """Set env vars minimal untuk discord_bot."""
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test.token.1234567890")
    monkeypatch.setenv("DISCORD_GUILD_ID", "123456789")
    monkeypatch.setenv("ALLOWED_USER_IDS", "123456789,987654321")


@pytest.fixture()
def main_bot(monkeypatch):
    """Jalankan ``main()`` dengan client/tree palsu; return (client, tree)."""
    import discord
    from discord import app_commands

    from tests.harness.discord_client import FakeDiscordClient

    trees: list = []

    class _RecordingTree(app_commands.CommandTree):
        def __init__(self, client):
            super().__init__(client)
            trees.append(self)

    def _client_factory(*args, **kwargs):
        client = FakeDiscordClient(*args, **kwargs)
        # FakeDiscordClient selalu membuat tree sendiri; main() butuh tree baru.
        client._connection._command_tree = None
        return client

    monkeypatch.setattr(discord, "Client", _client_factory)
    monkeypatch.setattr(FakeDiscordClient, "run", lambda *_a, **_k: None)
    monkeypatch.setattr(app_commands, "CommandTree", _RecordingTree)
    monkeypatch.setattr(dc_bot, "_discord_token", lambda: "fake-token")
    monkeypatch.setattr(dc_bot, "_DC_CLIENT", None)
    monkeypatch.setattr(dc_bot, "_DC_LOOP", None)
    monkeypatch.setattr(
        "alfa.core.security_boot_guard.check_runtime_security", lambda _name: None
    )

    dc_bot.main()
    assert trees, "main() harus membuat CommandTree"
    return dc_bot._DC_CLIENT, trees[0]


@pytest.fixture
def discord_client():
    """FakeDiscordClient fixture."""
    from tests.harness.discord_client import FakeDiscordClient
    return FakeDiscordClient()


class TestDiscordBotCommands:
    """Tes konfigurasi & helper yang dipakai command Discord."""

    def test_owner_ids_includes_default_owner(self, monkeypatch):
        """Owner default selalu diizinkan meski setting kosong."""
        monkeypatch.setattr(dc_bot, "_setting", lambda *_a, **_k: "")
        assert dc_bot.DEF_OWNER_ID in dc_bot._owner_ids()

    def test_channel_id_uses_setting_and_fallback(self, monkeypatch):
        monkeypatch.setattr(dc_bot, "_setting", lambda *_a, **_k: "12345")
        assert dc_bot._channel_id() == 12345

        monkeypatch.setattr(dc_bot, "_setting", lambda *_a, **_k: "bukan-angka")
        assert dc_bot._channel_id() == dc_bot.DEF_CHANNEL_ID

    def test_discord_token_empty_when_vault_fails(self, monkeypatch):
        """Kegagalan DB tidak boleh membuat main() crash saat membaca token."""

        class _BrokenDB:
            def get_sync_db(self):
                raise RuntimeError("db-down")

        monkeypatch.setattr(dc_bot, "_db", lambda: _BrokenDB())
        assert dc_bot._discord_token() == ""

    def test_split_stays_under_discord_limit(self):
        parts = dc_bot._split("x" * 5000)
        assert parts
        assert all(part.strip() for part in parts)
        assert all(len(part) <= 2000 for part in parts)


class TestDiscordBotEvents:
    """Tes event handler yang diregistrasi `main()`."""

    def test_main_registers_on_message_handler(self, main_bot):
        client, _tree = main_bot
        assert callable(getattr(client, "on_message", None))

    def test_main_registers_on_ready_handler(self, main_bot):
        client, _tree = main_bot
        assert callable(getattr(client, "on_ready", None))


class TestDiscordBotHelpers:
    """Tes helper functions."""

    def test_format_uptime(self):
        """Tes formatting uptime."""
        if hasattr(dc_bot, 'format_uptime'):
            result = dc_bot.format_uptime(3661)  # 1h 1m 1s
            assert "1h" in result
            assert "1m" in result
            assert "1s" in result

    def test_get_system_stats_discord(self, monkeypatch):
        """Tes get_system_stats untuk discord."""
        mock_stats = {"cpu": "10%", "ram": "50%", "disk": "30%"}
        monkeypatch.setattr("alfa.tools.get_system_stats", lambda: mock_stats)

        if hasattr(dc_bot, 'get_system_stats_discord'):
            result = dc_bot.get_system_stats_discord()
            assert "cpu" in result.lower() or "CPU" in result


class TestDiscordBotMain:
    """Tes main launcher."""

    def test_main_exits_if_no_token(self, capsys, monkeypatch):
        """Tes main() keluar jika token vault tidak ada."""
        monkeypatch.setattr(dc_bot, "_discord_token", lambda: "")
        monkeypatch.setattr(
            "alfa.core.security_boot_guard.check_runtime_security",
            lambda _name: None,
        )

        with pytest.raises(SystemExit) as exc:
            dc_bot.main()

        assert exc.value.code == 1
        assert "Token Discord tidak ada di vault" in capsys.readouterr().err

    @pytest.mark.parametrize("name", ["tanya", "swarm", "misi", "gabung", "situs"])
    def test_main_registers_slash_commands(self, main_bot, name):
        """Semua slash command nyata terdaftar di CommandTree."""
        import discord as _discord
        _client, tree = main_bot
        guild = _discord.Object(id=1066901364636139641)
        command = tree.get_command(name, guild=guild)
        assert command is not None
        assert command.name == name


class TestDiscordBotHarnessIntegration:
    """Tes integrasi dengan FakeDiscordClient harness."""

    @pytest.mark.asyncio
    async def test_fake_client_command_tree(self, discord_client):
        """Tes FakeDiscordClient command tree."""
        # Register a dummy command
        @discord_client.tree.command(name="test", description="Test command")
        async def test_cmd(interaction):
            await interaction.response_send_message("OK")

        # Call the command
        interaction = await discord_client.tree.call_command("test")
        assert interaction._response_sent
        assert interaction._response_content == "OK"

    @pytest.mark.asyncio
    async def test_fake_client_channels_messages(self, discord_client):
        """Tes channel message handling."""
        channel = discord_client.create_channel()
        user = discord_client.create_user()

        msg = await channel.send("Hello from " + user.name)
        assert msg.content == "Hello from TestUser"
        assert msg.author == user
        assert msg.channel == channel

        messages = channel.get_messages()
        assert len(messages) == 1
        assert messages[0].content == "Hello from TestUser"

    @pytest.mark.asyncio
    async def test_fake_client_interaction_response(self, discord_client):
        """Tes interaction response."""
        from tests.harness.discord_client import FakeInteraction

        interaction = FakeInteraction()
        await interaction.response_send_message("Test response")
        assert interaction._response_sent
        assert interaction._response_content == "Test response"

        await interaction.followup_send("Followup")
        assert "Followup" in interaction._response_content


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
