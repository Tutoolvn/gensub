from unittest.mock import Mock

from PyQt6.QtCore import QSettings

from buzz import branding
from buzz.locale import _
from buzz.widgets.about_dialog import AboutDialog
from buzz.widgets.menu_bar import MenuBar
from buzz.widgets.preferences_dialog.models.preferences import Preferences
from buzz.widgets.sidebar_widget import SidebarWidget
from buzz.widgets.support_dialog import SupportDialog
from tests.mock_qt import MockNetworkAccessManager, MockNetworkReply


class TestSupportDialog:
    def test_displays_qr_pixmap_and_closes(self, qtbot):
        dialog = SupportDialog()
        qtbot.add_widget(dialog)
        dialog.show()

        assert dialog.windowTitle() == f'{_("Support")} {branding.APP_NAME}'
        assert dialog.qr_label.pixmap() is not None
        assert not dialog.qr_label.pixmap().isNull()
        assert "VietQR" in dialog.subtitle_label.text()
        assert "VietQR" in dialog.caption_label.text()

        dialog.close_button.click()
        assert dialog.result() == SupportDialog.DialogCode.Accepted

    def test_sidebar_support_button_emits_signal(self, qtbot):
        sidebar = SidebarWidget()
        qtbot.add_widget(sidebar)

        spy = Mock()
        sidebar.support_requested.connect(spy)
        sidebar.support_button.click()

        spy.assert_called_once()

    def test_menu_bar_support_action_opens_dialog(self, qtbot, shortcuts):
        menu_bar = MenuBar(
            shortcuts=shortcuts, preferences=Preferences.load(QSettings())
        )
        qtbot.add_widget(menu_bar)

        assert menu_bar.findChild(SupportDialog) is None
        menu_bar.support_action.trigger()

        dialog = menu_bar.findChild(SupportDialog)
        assert isinstance(dialog, SupportDialog)
        dialog.close()

    def test_about_dialog_support_button_opens_dialog(self, qtbot):
        manager = MockNetworkAccessManager(reply=MockNetworkReply(data={}))
        about = AboutDialog(network_access_manager=manager)
        qtbot.add_widget(about)

        assert about.findChild(SupportDialog) is None
        about.support_button.click()

        dialog = about.findChild(SupportDialog)
        assert isinstance(dialog, SupportDialog)
        dialog.close()
