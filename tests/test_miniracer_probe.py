# -*- coding: utf-8 -*-

from unittest.mock import patch

from data_provider.miniracer_probe import is_miniracer_usable


def test_miniracer_probe_caches_result():
    with patch("data_provider.miniracer_probe._MINIRACER_USABLE", None):
        with patch("py_mini_racer.MiniRacer") as mock_cls:
            mock_cls.return_value.eval.return_value = 2
            assert is_miniracer_usable(force_recheck=True) is True
            assert is_miniracer_usable() is True
            assert mock_cls.call_count == 1
