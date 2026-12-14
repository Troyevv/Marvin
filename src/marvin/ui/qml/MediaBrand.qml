import QtQuick
import "."

Row {
    id:brand
    property real px:20
    spacing:px*.84
    Glyph { width:brand.px*1.6;height:width;symbol:Theme.warm?"media-covas":"media-marvin";color:Theme.warm?"#ffbd6d":"#f5fbff" }
    MediaText { height:brand.px*1.6;px:brand.px;font.letterSpacing:px*.26;strong:true;text:Theme.profile.toUpperCase() }
    MediaText { height:brand.px*1.6;px:brand.px;font.letterSpacing:px*.26;text:"MEDIA";color:Theme.warm?"#ffc175":"#c3e3ed" }
}
