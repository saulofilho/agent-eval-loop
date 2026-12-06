from agent_eval_loop.redact import redact, redact_text


def test_email():
    assert redact_text("write to ana.b+x@example.com.br now") == "write to [EMAIL] now"


def test_valid_cpf_is_redacted_with_or_without_punctuation():
    assert redact_text("cpf 529.982.247-25") == "cpf [CPF]"
    assert redact_text("cpf 52998224725") == "cpf [CPF]"


def test_invalid_cpf_and_order_numbers_stay():
    assert redact_text("order 529.982.247-26") == "order 529.982.247-26"
    assert redact_text("order 12345678901") == "order 12345678901"
    assert redact_text("111.111.111-11") == "111.111.111-11"


def test_cnpj():
    assert redact_text("cnpj 11.222.333/0001-81") == "cnpj [CNPJ]"
    assert redact_text("cnpj 11.222.333/0001-82") == "cnpj 11.222.333/0001-82"


def test_card_needs_luhn():
    assert redact_text("card 4111 1111 1111 1111") == "card [CARD]"
    assert redact_text("card 4111-1111-1111-1111") == "card [CARD]"
    assert redact_text("id 4111 1111 1111 1112") == "id 4111 1111 1111 1112"


def test_secrets():
    for secret in ("sk-ant-api03-abcdefghijklmnop", "sk-proj-abcdefghijklmnopqrst",
                   "AKIAABCDEFGHIJKLMNOP", "ghp_" + "a" * 36, "xoxb-1234567890-abc",
                   "Bearer abc.def-ghi_jkl",
                   "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N"):
        assert redact_text(f"key={secret} end") == "key=[SECRET] end", secret


def test_nested_values_and_secret_field_names():
    data = {
        "messages": [{"content": "mail me at a@b.co"}],
        "api_key": "plain-looking",
        "X-Api-Key": "plain",
        "access_token": "x",
        "max_tokens": "100",
        "tokens_in": 5,
        "n": 3.5,
        "flag": True,
    }
    assert redact(data) == {
        "messages": [{"content": "mail me at [EMAIL]"}],
        "api_key": "[SECRET]",
        "X-Api-Key": "[SECRET]",
        "access_token": "[SECRET]",
        "max_tokens": "100",
        "tokens_in": 5,
        "n": 3.5,
        "flag": True,
    }
